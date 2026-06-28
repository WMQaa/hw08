import sqlite3
from typing import List, Tuple, Union

# 全局常量统一管理
DB_PATH = "knowledge_base.db"
DB_TIMEOUT = 15
SINGLE_COL_TABLES = {"full_poems", "full_idiom", "slang_words", "proverb_sentence", "black_word"}
DOUBLE_COL_TABLES = {"all_protect", "poet_alias", "error_words"}

# 数据库上下文管理器：自动提交、关闭连接，杜绝锁库
class DBHandler:
    def __init__(self):
        self.conn = None
        self.cur = None

    def __enter__(self):
        self.conn = sqlite3.connect(DB_PATH, timeout=DB_TIMEOUT)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=NORMAL;")
        self.cur = self.conn.cursor()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.conn:
            if exc_type is None:
                self.conn.commit()
            self.conn.close()

    def execute(self, sql: str, params=()):
        return self.cur.execute(sql, params)

    def executemany(self, sql: str, data):
        self.cur.executemany(sql, data)

# 创建全部数据表
def init_tables():
    table_sql_list = [
        "CREATE TABLE IF NOT EXISTS all_protect (word TEXT PRIMARY KEY, type TEXT)",
        "CREATE TABLE IF NOT EXISTS poet_alias (alias TEXT, real_name TEXT, PRIMARY KEY(alias, real_name))",
        "CREATE TABLE IF NOT EXISTS full_poems (sentence TEXT PRIMARY KEY)",
        "CREATE TABLE IF NOT EXISTS full_idiom (idiom TEXT PRIMARY KEY)",
        "CREATE TABLE IF NOT EXISTS slang_words (word TEXT PRIMARY KEY)",
        "CREATE TABLE IF NOT EXISTS proverb_sentence (sentence TEXT PRIMARY KEY)",
        "CREATE TABLE IF NOT EXISTS black_word (word TEXT PRIMARY KEY)",
        "CREATE TABLE IF NOT EXISTS error_words (wrong TEXT PRIMARY KEY, correct TEXT)"
    ]
    with DBHandler() as db:
        for sql in table_sql_list:
            db.execute(sql)
    print("✅ 数据表初始化完成")

# 内置基础词库写入
def insert_base_data():
    base_data = {
        "poet_alias": [
            ("青莲居士","李白"),("诗仙","李白"),("谪仙人","李白"),
            ("香山居士","白居易"),("诗魔","白居易"),("江州司马","白居易"),
            ("摩诘居士","王维"),("诗佛","王维"),("王右丞","王维"),
            ("六一居士","欧阳修"),("醉翁","欧阳修"),("东坡居士","苏轼"),
            ("易安居士","李清照"),("稼轩居士","辛弃疾"),("少陵野老","杜甫"),
            ("诗圣","杜甫"),("杜工部","杜甫"),("诗鬼","李贺"),("放翁","陆游")
        ],
        "all_protect": [
            ("辛亥革命","历史事件"),("五四运动","历史事件"),("贞观之治","历史事件"),
            ("长城","名胜古迹"),("故宫","名胜古迹"),("光合作用","生物术语"),
            ("勾股定理","数学术语"),("三国演义","名著"),("袁隆平","时代人物"),
            ("屠呦呦","时代人物"),("钱学森","科学家")
        ],
        "full_poems": [
            "床前明月光，疑是地上霜。举头望明月，低头思故乡。",
            "会当凌绝顶，一览众山小。",
            "人生自古谁无死，留取丹心照汗青。",
            "先天下之忧而忧，后天下之乐而乐。",
            "采菊东篱下，悠然见南山。"
        ],
        "full_idiom": ["春暖花开","卧薪尝胆","三顾茅庐","悬梁刺股"],
        "slang_words": ["咱","咋","好家伙","贼"],
        "proverb_sentence": ["一寸光阴一寸金，寸金难买寸光阴"],
        "black_word": ["666","绝绝子","yyds","破防"],
        "error_words": [
            ("在","再"),("既","即"),("分辨","分辩"),("度过","渡过"),("权利","权力"),
            ("座","坐"),("燥","躁"),("密","蜜"),("须","需"),("像","象"),("宵","霄")
        ]
    }
    with DBHandler() as db:
        db.executemany("INSERT OR IGNORE INTO poet_alias(alias,real_name) VALUES (?,?)", base_data["poet_alias"])
        db.executemany("INSERT OR IGNORE INTO all_protect(word,type) VALUES (?,?)", base_data["all_protect"])
        db.executemany("INSERT OR IGNORE INTO full_poems(sentence) VALUES (?)", [(i,) for i in base_data["full_poems"]])
        db.executemany("INSERT OR IGNORE INTO full_idiom(idiom) VALUES (?)", [(i,) for i in base_data["full_idiom"]])
        db.executemany("INSERT OR IGNORE INTO slang_words(word) VALUES (?)", [(i,) for i in base_data["slang_words"]])
        db.executemany("INSERT OR IGNORE INTO proverb_sentence(sentence) VALUES (?)", [(i,) for i in base_data["proverb_sentence"]])
        db.executemany("INSERT OR IGNORE INTO black_word(word) VALUES (?)", [(i,) for i in base_data["black_word"]])
        db.executemany("INSERT OR IGNORE INTO error_words(wrong,correct) VALUES (?,?)", base_data["error_words"])
    print("✅ 基础词条写入完成")

# 批量新增自定义词条（兼容空列表，自动格式化参数）
def batch_add(table_name: str, data: Union[List[str], List[Tuple[str, str]]]):
    if not data:
        print(f"⚠️ {table_name} 传入空列表，跳过操作")
        return
    if table_name not in SINGLE_COL_TABLES and table_name not in DOUBLE_COL_TABLES:
        print(f"❌ 不存在数据表 {table_name}，终止操作")
        return

    insert_rows = []
    sql = ""
    if table_name in SINGLE_COL_TABLES:
        col_map = {"full_poems":"sentence","full_idiom":"idiom","slang_words":"word","proverb_sentence":"sentence","black_word":"word"}
        col = col_map[table_name]
        sql = f"INSERT OR IGNORE INTO {table_name}({col}) VALUES (?)"
        for item in data:
            insert_rows.append((item,) if not isinstance(item, tuple) else item)
    else:
        sql_map = {"all_protect":"INSERT OR IGNORE INTO all_protect(word,type) VALUES (?,?)","poet_alias":"INSERT OR IGNORE INTO poet_alias(alias,real_name) VALUES (?,?)","error_words":"INSERT OR IGNORE INTO error_words(wrong,correct) VALUES (?,?)"}
        sql = sql_map[table_name]
        insert_rows = data

    with DBHandler() as db:
        db.executemany(sql, insert_rows)
    print(f"✅ {table_name} 批量导入完成，共{len(insert_rows)}条")

if __name__ == "__main__":
    init_tables()
    insert_base_data()
    # 自定义词条扩容示例，取消注释即可使用
    # batch_add("error_words", [("帐","账"),("峻","竣")])
    # batch_add("all_protect", [("本草纲目","古籍"),("邓稼先","科学家")])