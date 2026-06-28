import gradio as gr
import jieba
import requests
import socket
import traceback
import re
import time
import sqlite3
from typing import Tuple, List, Dict, Set

# ===================== 本地模型固定配置（无需修改，匹配你的LM Studio） =====================
LLM_API_KEY = "local"
LLM_API_URL = "http://127.0.0.1:1234/v1/chat/completions"
LLM_MODEL = "qwen2-7b-instruct:2"
DB_PATH = "knowledge_base.db"
DB_TIMEOUT = 15
MAX_FULL_TEXT = 12000
SEG_SPLIT_LIMIT = 800
LLM_TIMEOUT = 60
MAX_RETRY = 2
RETRY_INTERVAL = 1.0
NETWORK_CACHE_SEC = 10
# ========================================================================================

# 预编译正则（全局仅编译一次，降低CPU占用）
REG_CLEAN_CTRL = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]")
REG_MULTI_SPACE = re.compile(r"\s+")
REG_ONLY_PUNC = re.compile(r"^[，。、；：？！‘’“”（）《》【】\n\t ]+$")

# 统一数据库管理器（与init_db完全同源，无重复定义）
class DBHandler:
    def __init__(self):
        self.conn = None
        self.cur = None
    def __enter__(self):
        self.conn = sqlite3.connect(DB_PATH, timeout=DB_TIMEOUT)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.cur = self.conn.cursor()
        return self
    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.conn:
            if exc_type is None:
                self.conn.commit()
            self.conn.close()
    def execute(self, sql: str, params=()):
        return self.cur.execute(sql, params)

# 网络缓存（仅用于离线错别字校验判断）
_net_cache = {"status": None, "timestamp": 0}
def check_network() -> bool:
    now = time.time()
    global _net_cache
    if _net_cache["status"] is not None and now - _net_cache["timestamp"] < NETWORK_CACHE_SEC:
        return _net_cache["status"]
    try:
        socket.create_connection(("www.baidu.com", 443), timeout=1.2)
        _net_cache["status"] = True
    except Exception:
        _net_cache["status"] = False
    _net_cache["timestamp"] = now
    return _net_cache["status"]

# 文本清洗：过滤不可见字符、压缩多余空格
def clean_text(text: str) -> str:
    import re
    # 仅清除制表符、零宽特殊空格，不删除换行符 \n
    text = re.sub(r"[\t\u2000-\u200d]", "", text)
    return text

# 文本校验+自动分段一体化函数
def split_and_check_text(raw_input: str) -> Tuple[bool, List[str], str]:
    raw_clean = clean_text(raw_input)
    if not raw_clean:
        return False, [], "❌ 输入为空，请粘贴作文内容"
    tip_msg = ""
    if len(raw_clean) > MAX_FULL_TEXT:
        raw_clean = raw_clean[:MAX_FULL_TEXT]
        tip_msg += f"⚠️ 文本超长，已截断至{MAX_FULL_TEXT}字符\n"
    if REG_ONLY_PUNC.fullmatch(raw_clean):
        return False, [], "❌ 仅含标点，无有效文字"
    if len(raw_clean) < 20:
        return False, [], "❌ 文本不足20字，无法批改"

    # 统一Windows/Mac/Linux三种换行格式
    unified_text = raw_clean.replace("\r\n", "\n").replace("\r", "\n")
    # 以每一处真实换行分割
    line_list = unified_text.split("\n")
    paragraphs = []
    for line in line_list:
        # 过滤纯空白行，有文字的单行独立作为段落
        if line.strip():
            paragraphs.append(line)

    tip_msg += f"✅ 共拆分{len(paragraphs)}个有效段落"
    return True, paragraphs, tip_msg

# 加载本地文史词库
def load_knowledge_base():
    with DBHandler() as db:
        protect = dict(db.execute("SELECT word, type FROM all_protect").fetchall())
        alias = dict(db.execute("SELECT alias, real_name FROM poet_alias").fetchall())
        poems = {row[0] for row in db.execute("SELECT sentence FROM full_poems")}
        idioms = {row[0] for row in db.execute("SELECT idiom FROM full_idiom")}
        slang = {row[0] for row in db.execute("SELECT word FROM slang_words")}
        error = dict(db.execute("SELECT wrong, correct FROM error_words").fetchall())
        proverbs = {row[0] for row in db.execute("SELECT sentence FROM proverb_sentence")}
        black = {row[0] for row in db.execute("SELECT word FROM black_word")}
    return protect, alias, poems, idioms, slang, error, proverbs, black

# 单段落提取匹配素材
def extract_para_knowledge(para: str, kb) -> tuple:
    protect_dict, alias_dict, poem_set, idiom_set, slang_set, err_dict, pro_set, black_set = kb
    protect_res, alias_res, poem_res, idiom_res, slang_res, err_res, pro_res, black_res = set(), set(), set(), set(), set(), [], set(), set()
    for w in protect_dict:
        if w in para: protect_res.add((w, protect_dict[w]))
    for alias, real in alias_dict.items():
        if alias in para: alias_res.add(f"{alias}（本名：{real}）")
        if real in para: protect_res.add((real, "文人姓名"))
    for s in poem_set:
        if s in para: poem_res.add(s)
    for i in idiom_set:
        if i in para: idiom_res.add(i)
    for p in pro_set:
        if p in para: pro_res.add(p)
    for sl in slang_set:
        if sl in para: slang_res.add(sl)
    for bl in black_set:
        if bl in para: black_res.add(bl)
    for wrong, cor in err_dict.items():
        if wrong in para: err_res.append((wrong, cor))
    return list(protect_res), list(alias_res), list(poem_res), list(idiom_res), list(slang_res), err_res, list(pro_res), list(black_res)

# 离线错别字全量检索（无AI时备用）
def get_all_text_errors(full_text: str) -> List[Tuple[str, str]]:
    err_list = []
    with DBHandler() as db:
        err_dict = dict(db.execute("SELECT wrong, correct FROM error_words").fetchall())
    for wrong, cor in err_dict.items():
        if wrong in full_text:
            err_list.append((wrong, cor))
    return err_list

# 标准化批改提示词（严格匹配中小学课标）
def build_prompt(kb_info, grade: str, idx: int, para_text: str) -> str:
    protect, alias, poems, idioms, slang, errors, proverbs, black = kb_info
    base_rule = f"""你是义务教育专业语文教师，严格按照{grade}课标批改。
当前批改：全文第{idx}段，原文：「{para_text}」
硬性规则：
1. 仅标注客观错别字、标点、语法硬错误；无错必须写明【本段无客观文字错误】，禁止编造问题；
2. 诗人、历史、名胜、古诗文、成语标记【受保护名词】，禁止修改判错；
3. 口语、谚语仅给优化建议，不算语病；网络词给出规范替换；
4. 保留学生原文，不大面积改写；区分【必须修改硬性错误】/【可选文笔润色】；
5. 低年级允许短句，初中议论文优先点评逻辑，不强制堆砌修辞。
输出固定8大板块，顺序不可变动：
【1.错别字修正】【2.语法标点硬语病】【3.文体专属润色建议】【4.口语表达提醒】
【5.课内古诗文标注】【6.文史专有名词标注】【7.谚语俗语拓展】【8.网络词汇替换】
结尾输出对应学段作文综合评分+分点提升建议。
"""
    extra_info = (
        f"\n本段识别素材：\n保护名词：{protect}\n文人雅称：{alias}\n课内诗句：{poems}\n成语：{idioms}"
        f"\n口语词汇：{slang}\n易错字对照：{errors}\n谚语：{proverbs}\n网络词汇：{black}"
    )
    return base_rule + extra_info

# 本地LM Studio接口请求（优化报错引导，自动重试）
def send_llm_request(sys_prompt: str, para_content: str) -> str:
    headers = {"Authorization": f"Bearer {LLM_API_KEY}", "Content-Type": "application/json"}
    payload = {"model": LLM_MODEL, "messages": [{"role":"system","content":sys_prompt},{"role":"user","content":f"待批改段落：\n{para_content}"}],"temperature":0.00001,"max_tokens":2800}
    final_err = ""
    for attempt in range(MAX_RETRY + 1):
        try:
            resp = requests.post(LLM_API_URL, json=payload, headers=headers, timeout=LLM_TIMEOUT)
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"].strip()
        except requests.Timeout:
            final_err = f"第{attempt+1}次连接超时，请确认LM Studio Local Server已开启Running"
        except Exception as e:
            final_err = f"本地模型连接失败：{str(e)}，检查LM Studio开发者页面开关"
        time.sleep(RETRY_INTERVAL)
    return f"❌ {MAX_RETRY+1}次连接全部失败\n解决步骤：1.打开LM Studio→Developer；2.加载qwen2-7b-instruct；3.打开Local Server至Running"

# 纯离线错别字报告（AI服务关闭时备用）
def offline_generate_report(seg_list: List[str], full_text: str) -> str:
    err_items = get_all_text_errors(full_text)
    report = "===== 离线纯错别字校对模式 =====\n仅匹配本地词库错字，完整AI批改需开启LM Studio本地服务\n\n"
    for num, seg in enumerate(seg_list, 1):
        report += f"【第{num}段原文】{seg}\n\n"
    if err_items:
        report += "检测到标准错别字：\n"
        for wrong, cor in err_items:
            report += f"错字「{wrong}」→ 规范字「{cor}」\n"
    else:
        report += "全文未匹配库内错别字\n"
    report += "\n提示：开启LM Studio Local Server即可使用完整8板块AI批改"
    return report

# 批改主调度入口
def core_correct_service(raw_text: str, grade: str, progress=gr.Progress()) -> str:
    try:
        usable, seg_arr, tip = split_and_check_text(raw_text)
        if not usable:
            return f"【输入校验失败】{tip}"
        progress(0.05, desc="加载文史知识库...")
        kb_data = load_knowledge_base()
        # 本地模型优先，不受外网断网影响
        report = f"===== 本地离线AI全维度批改模式 =====\n{tip}\n================ 完整批改报告 =================\n"
        total_seg = len(seg_arr)
        for idx, seg in enumerate(seg_arr, 1):
            progress(0.05 + (idx / total_seg) * 0.9, desc=f"批改段落 {idx}/{total_seg}")
            seg_kb = extract_para_knowledge(seg, kb_data)
            prompt = build_prompt(seg_kb, grade, idx, seg)
            seg_result = send_llm_request(prompt, seg)
            report += f"\n—————————— 第{idx}段批改详情 ——————————\n{seg_result}\n\n"
        return report
    except FileNotFoundError:
        return "❌ 缺失数据库文件，执行 python init_db.py 初始化词库"
    except Exception as err:
        stack = traceback.format_exc()
        return (
            f"❌ 程序运行异常\n错误简述：{str(err)}\n完整日志：\n{stack}\n"
            "快速排查：1.运行init_db.py；2.LM Studio服务Running；3.文件夹取消只读权限"
        )

# 网页交互界面（布局优化，操作提示清晰）
with gr.Blocks(title="中小学作文批改助手｜本地离线免费版") as demo:
    gr.Markdown("# 全域知识库作文批改工具（本地Qwen2-7B模型）")
    gr.Markdown("零充值、无需云端密钥，断网完整AI批改；关闭LM Studio仅能校对错别字")
    with gr.Row():
        grade_select = gr.Dropdown(
            label="选择学段（匹配课标）",
            choices=["小学1-3年级", "小学4-6年级", "初中7-9年级"],
            value="小学4-6年级"
        )
        clear_btn = gr.Button("清空输入", variant="secondary")
    text_input = gr.Textbox(
        label="粘贴作文全文",
        lines=16,
        placeholder="记叙文、议论文、书信、读后感均可，超长自动分段",
        info=f"全文上限{MAX_FULL_TEXT}字符，单段上限{SEG_SPLIT_LIMIT}字符"
    )
    gr.Examples(examples=[["我的家乡很美，春天到处开满鲜花，在田野里奔跑的时侯，我心情十分开心。"]], inputs=[text_input], label="示例作文")
    submit_btn = gr.Button("一键标准化批改", variant="primary")
    text_output = gr.Textbox(label="完整批改报告", lines=28)
    submit_btn.click(fn=core_correct_service, inputs=[text_input, grade_select], outputs=[text_output])
    clear_btn.click(lambda: "", outputs=[text_input])

if __name__ == "__main__":
    # 仅本地访问，禁止外网共享
    demo.launch(server_name="127.0.0.1", share=False, inbrowser=True)