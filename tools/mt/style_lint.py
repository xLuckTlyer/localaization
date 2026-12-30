#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""100% 全语料确定性风格与质量 Linter（与 qa_check.py 互补）。

纯 Python 3 标准库，零外部依赖，跨游戏/跨引擎复用。

五大高信噪比规则族 + 可选世界观穿越词检查（正文检查前统一经 qa_check.strip_marks_and_urls 剥离占位符/富文本标签、URL 并解转义 HTML 实体）：
  1. 角色声线与敬称一致（L_VOICE_FORBIDDEN [high]、L_VOICE_HONORIFIC [medium]，检查前剥离 <i>...</i> 舞台旁白）
  2. 原译否定极性筛查（L_NEGATION_MISMATCH [low]，仅限拉丁语系原文，含高频惯用语与反义疑问豁免）
  3. 翻译腔扫描（L_TRANSLATIONESE [low]）
  4. 错别字、虚词叠字与全库异体分裂（L_TYPO_VARIANT [high]、L_FUNC_STUTTER [medium]、L_VARIANT_DRIFT [medium]）
  5. 跨文件/跨分片未登记次级专名漂移（L_TERM_DRIFT [medium]，仅限拉丁语系原文，含最长 span 覆盖掩码与 Pass C 降噪）
  6. 可选非中式世界观文化穿越词（L_WORLDVIEW_ANACHRONISM [low]，默认关闭，仅 --worldview non-cn 开启）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

if __package__:
    from . import build_web_packs as packs, prescan_entities as prescan, qa_check
else:
    import build_web_packs as packs
    import prescan_entities as prescan
    import qa_check


Row = dict[str, Any]

SEVERITY_RANK = {"none": 99, "high": 3, "medium": 2, "low": 1}
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
SENT_SPLIT_RE = re.compile(r"[.!?]+")
ASCII_ALNUM_RE = re.compile(r"[A-Za-z0-9]")
LATIN_LETTER_RE = re.compile(r"[A-Za-z]")
NON_LATIN_SCRIPT_RE = re.compile(r"[\u0400-\u04FF\u3040-\u309F\u30A0-\u30FF\uAC00-\uD7AF\u4e00-\u9fff]")


def _is_latin_source(text: str) -> bool:
    """判断原文是否以拉丁字母为主（拉丁字母 ≥ 2 且严格多于西里尔/假名/谚文/汉字）。"""
    latin_count = len(LATIN_LETTER_RE.findall(text or ""))
    if latin_count < 2:
        return False
    non_latin_count = len(NON_LATIN_SCRIPT_RE.findall(text or ""))
    return latin_count > non_latin_count

# --- 1. 角色声线归属辅助正则 ---
CTX_SPEAKER_RE = re.compile(
    r"(?i)(?:speaker|locutor|character|角色|说话人)\s*[:=：]\s*([^\r\n;,|]+)"
)
CTX_BRACKET_RE = re.compile(r"(?:^|\s)[\[\(【（]([^\]\)】）\r\n]{1,40})[\]\)】）]")
ORIG_SPEAKER_RE = re.compile(r"^([A-Za-z0-9_' -]{2,40})\s*[:：]")
EN_FIRST_PERSON_RE = re.compile(r"(?<![A-Za-z])(?:I|I'm|I've|I'll|I'd|me|my|mine|myself)(?![A-Za-z])")
ZH_GENERIC_WO_RE = re.compile(r"(?<![自敌忘无你他她])我(?!们)")
ZH_NI_RE = re.compile(r"你(?!们)")
ZH_FIRST_PERSON_PRONOUNS = frozenset({
    "俺", "咱", "老夫", "老朽", "在下", "本王", "本座", "本官", "本尊",
    "奴家", "奴婢", "臣妾", "寡人", "朕", "贫道", "贫僧", "老道",
    "小人", "小的", "鄙人", "卑职", "末将", "老子", "吾", "予", "余", "妾身",
})
ITALIC_STAGE_DIR_RE = re.compile(
    r"(?:<i\b[^>]*>.*?</i>|&lt;i\b(?:(?!(?:&lt;|&gt;)).)*&gt;.*?&lt;/i&gt;)",
    re.IGNORECASE | re.DOTALL,
)
DEFAULT_CONTAINER_KEYS = ("results", "items", "data", "value", "strings", "units", "entries", "terms")

# --- 2. 否定极性筛查 ---
EN_ABBREV_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|St|Prof|Capt|Cmdr|Gen|Col|Lt|Sgt|vs|etc|e\.g|i\.e)\.", re.IGNORECASE)
EN_NEG_RE = re.compile(
    r"\b(?:"
    r"never|cannot|can't|won't|don't|doesn't|didn't|"
    r"must\s+not|mustn't|should\s+not|shouldn't|would\s+not|wouldn't|"
    r"could\s+not|couldn't|do\s+not|does\s+not|did\s+not|"
    r"no\s+longer|no\s+one|none|nothing|nobody|nowhere|neither|without"
    r")\b",
    re.IGNORECASE,
)
EN_TAG_QUESTION_RE = re.compile(
    r",\s*(?:don't|doesn't|didn't|won't|wouldn't|shouldn't|can't|couldn't)\s+"
    r"(?:you|ya|we|they|he|she|it)(?:\s*\?+|\s*[\"'”’\)\]]*\s*$)",
    re.IGNORECASE,
)
EN_RHETORICAL_LEAD_Q_RE = re.compile(
    r"(?:^|[.!?;]\s*)[\"'“‘(\[\s—–-]*"
    r"(?:don't|didn't|can't|couldn't|shouldn't|wouldn't|won't)\s+(?:you|ya|we)\b",
    re.IGNORECASE,
)
EN_CANT_YOU_Q_RE = re.compile(r"\bcan't\s+(?:you|ya)\b", re.IGNORECASE)
DEFAULT_NEGATION_EXEMPTIONS = (
    "cannot wait", "can't wait", "couldn't wait", "could not wait",
    "no problem", "no trouble", "no worries", "no sweat",
    "don't worry", "do not worry", "never fear", "don't fret", "do not fret", "don't sweat",
    "never mind", "nevermind",
    "no wonder",
    "not only", "not just", "not merely",
    "nothing but", "nothing short of", "nothing less than", "nothing more than", "next to nothing",
    "can't help", "cannot help", "couldn't help", "could not help",
    "no doubt", "without a doubt", "without doubt", "beyond a doubt", "beyond doubt",
    "no matter", "none other", "no other than",
    "without fail", "without hesitation", "without delay", "without warning",
    "without a word", "without a trace", "without a scratch", "without a hitch", "without question",
    "don't mention it", "do not mention it",
    "don't you dare", "why don't we", "why don't you", "why not",
    "wouldn't you know", "couldn't be better", "couldn't care less",
    "never say die", "better late than never", "now or never",
    "you never know", "if nothing else", "for nothing", "nothing doing",
    "nevertheless", "nonetheless", "hardly",
    "don't say anything", "do not say anything", "say nothing", "do nothing",
    "won't say a thing", "will not say a thing", "won't say a word",
    "me neither", "neither did", "neither do", "neither will",
    "expect nothing less", "expected nothing less", "nothing more", "nothing less",
    "nothing except", "nothing to do with", "nothing stops",
    "if you don't mind", "if you do not mind", "wouldn't mind", "would not mind",
    "do not fear", "don't ya worry", "never fail to", "never ceases to", "never cease to",
    "never before", "can't be too careful", "never be too careful",
    "won't be long", "will not be long", "wouldn't be surprised", "would not be surprised",
    "could not care less", "cannot care less", "can't care less",
    "do not forget", "don't forget", "do not waste", "don't waste",
    "without any trouble", "without too much trouble", "without much trouble",
    "without much of a doubt", "without fault", "doesn't take much", "does not take much",
    "didn't pull any punches", "doesn't mess around", "twas nothing", "it was nothing",
    "don't like", "do not like", "don't get it", "do not get it",
    "don't care", "do not care", "can't remember", "cannot remember", "never remember",
    "don't know", "do not know", "knows nothing", "know nothing",
    "can't take much more", "cannot bear", "can't bear", "could not bear", "couldn't bear",
    "could not be clearer", "couldn't be clearer", "would not dare", "wouldn't dare",
    "don't think", "do not think", "didn't think", "did not think",
    "won't help", "will not help",
)
ZH_NEG_RE = re.compile(
    r"不|没|沒|無|无|非|别|別|勿|未|绝|絕|休|莫|否|难|難|毫|禁|拒|免|岂|豈|毋|"
    r"何曾|何尝|何必|何须|哪有|哪会|哪能|哪敢|怎会|怎能|怎敢|谈不上|算不上|"
    r"懒得|省得|免得|罢了|而已|停|止|断|失|缺|空|零|毫无|岂敢|休想|别想|甭|"
    r"忌|放弃|取消|摆脱|回避|省去|"
    r"最多|至多|顶多|还了得|岂止|拉倒|打住|作罢|免谈|休要|"
    r"少(?:给我|来|说|废话|提|碰|管|胡说|装|惹|在这)|"
    r"哪儿|凭什么|何干|蒙在鼓里|回天乏术|素昧平生|反对|袖手旁观|守口如瓶|保持沉默|"
    r"省省|省点|瞒着|离了|除掉|切记|怎么可能|势同水火|到头了|分内|少跟我|厌恶|"
    r"寡言|惜字如金|言胜过早|谁又|谁让|谁问|管得着|太晚了|分量有限|懂什么|"
    r"直到[^。！？\n]{1,24}才|化为乌有|独自|怕什么|万籁俱寂"
)

# --- 3. 翻译腔 ---
TRANSLATIONESE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("弱动词「进行」+抽象动作", re.compile(r"进行(?!到底|下去|不下|曲|到|中|顺利|光合)(?:了|着|过)?[\u4e00-\u9fff]{2,4}")),
    (
        "弱动词「作出/作成」+抽象名词",
        re.compile(r"作[出成](?:了|过)?[\u4e00-\u9fff]{0,3}的?(?:决定|反应|努力|贡献|尝试|选择|回应|牺牲|让步|判断|解释|承诺|改变|调整|扩大|妥协)"),
    ),
    ("生硬连接「这意味着」", re.compile(r"这意味着")),
    ("生硬结果从句「如此……以致」", re.compile(r"如此[^\n。！？；]{1,10}以致")),
    (
        "机械时间从句「当……的时候」",
        re.compile(r"当(?!年|时(?!间|机|刻|代|辰)|初|天(?!空|气|亮|黑|色)|晚(?!风|霞|宴|餐)|下|日(?!出|落|暮)|夜(?!晚|幕|色|空|里|间)|今|前|然|作|成|做|真|面|场|众|着|上|选|任|值|班|差|官|兵|妈|爸|守|小)[^。！？；，、\n—]{2,16}的时候"),
    ),
    ("生硬身份引导「作为一个」", re.compile(r"作为一个")),
)
CLAUSE_SPLIT_RE = re.compile(r"[，。！？；：、\n\r……——「」『』“”\"()（）]+")

# --- 4. 错字、异体漂移与 CJK 候选片断停用词 ---
CJK_SPAN_STOPWORDS = frozenset({
    "一步", "一点", "一样", "一起", "一些", "什么", "怎么", "我们", "你们", "他们", "她们", "它们",
    "咱们", "哪里",
    "自己", "没有", "可以", "已经", "不是", "就是", "还是", "或者", "因为", "所以", "如果", "但是",
    "虽然", "而且", "然后", "现在", "这里", "那里", "这个", "那个", "这些", "那些", "知道", "觉得",
    "时候", "东西", "地方", "人们", "事情", "一下", "一直", "应该", "必须", "可能", "需要", "开始",
    "继续", "以及", "之后", "之前", "以为", "的话", "于是", "不过", "只是", "甚至", "其实", "当然",
    "非常", "十分", "实在", "完全", "所有", "一切", "任何", "每个", "有些", "很多", "那么", "这么",
    "如此", "怎样", "如何", "为什么", "干嘛", "哈哈", "呵呵", "嘿嘿", "嗯嗯", "好好", "慢慢", "快快",
    "悄悄", "轻轻", "渐渐", "仅仅", "刚刚", "常常", "往往", "堂堂", "深深", "远远", "紧紧", "稳稳",
    "静静", "默默", "明明", "偏偏", "恰好", "仿佛", "似乎", "好像", "就像",
    "起来", "下来", "上去", "下去", "出来", "进去", "过来", "过去", "回来", "回去",
    "说道", "问道", "答道", "笑道", "喊道", "叫道", "看着", "听着", "想着", "说着",
    "不会", "不能", "不要", "不知", "不可", "不同", "只要", "只有", "无论", "不管",
})
NEAR_REPEAT_STOPWORDS = CJK_SPAN_STOPWORDS  # 兼容旧引用别名
EDGE_PARTICLES = frozenset(
    "的了着过地得吗呢吧啊呀哦嗯把被在和与或而但却就也都还又很太更最才只这那他她它我你您"
    "之们其于以为即便且则若虽因所由向从对给让叫令使将"
)

DEFAULT_TYPO_VARIANTS: tuple[tuple[str, str], ...] = (
    ("既使", "即使"),
    ("即然", "既然"),
    ("即始", "即使"),
    ("迫不急待", "迫不及待"),
    ("走头无路", "走投无路"),
    ("再接再励", "再接再厉"),
    ("按步就班", "按部就班"),
    ("名符其实", "名副其实"),
    ("一愁莫展", "一筹莫展"),
    ("穿流不息", "川流不息"),
    ("莫明其妙", "莫名其妙"),
    ("默守成规", "墨守成规"),
    ("脉博", "脉搏"),
    ("松驰", "松弛"),
    ("震憾", "震撼"),
    ("秘决", "秘诀"),
    ("决窍", "诀窍"),
    ("坐阵", "坐镇"),
    ("付予", "赋予"),
    ("终就", "终究"),
)

DEFAULT_VARIANT_PAIRS: tuple[tuple[str, str], ...] = (
    ("账号", "帐号"),
    ("作为", "做为"),
    ("其他", "其它"),
    ("部署", "布署"),
    ("仓皇", "仓惶"),
    ("装潢", "装璜"),
    ("防御", "防禦"),
    ("抵御", "抵禦"),
    ("家伙", "傢伙"),
    ("连结", "连接"),
    ("痕迹", "痕跡"),
    ("好象", "好像"),
)

# 4b. 高频中文虚词/助词相邻叠字错别字（高信噪比确定性检测 + 精准合法跨词邻接白名单）
FUNC_STUTTER_RE = re.compile(r"([的在着了都把被将是此这那])\1")
FUNC_STUTTER_ALLOW_RE = re.compile(
    r"目的的|的的确确"
    r"|现在在|存在在|实实在在|所在在|内在在|外在在"
    r"|执着着|沉着着"
    r"|了了解|不了了|明了了|终了了|草草了了|不甚了了|小时了了|了了无几|了了分明|了了数语|了了数笔|了了于心"
    r"|大都都|首都都|古都都|国都都|王都都|帝都都|成都都|故都都"
    r"|一把把|火把把"
    r"|棉被被|植被被"
    r"|大将将|老将将|主将将|副将将|武将将|战将将|神将将|名将将|守将将|将将好|将将够"
    r"|但是是|总是是|可是是|只是是|还是是|或是是|是是非|是是是"
    r"|(?:因|如|从|至|自)此此(?:处|地|次|事|时|人|物|刻|番|类|种|后|前|外|间)"
)


def _check_func_stutter(entry: Row, zh_clean: str) -> list[Row]:
    if not CJK_RE.search(zh_clean):
        return []
    matches = list(FUNC_STUTTER_RE.finditer(zh_clean))
    if not matches:
        return []
    allow_spans = [am.span() for am in FUNC_STUTTER_ALLOW_RE.finditer(zh_clean)]
    out: list[Row] = []
    for m in matches:
        s, e = m.span()
        if any(a_s <= s and e <= a_e for a_s, a_e in allow_spans):
            continue
        ctx = zh_clean[max(0, s - 2) : min(len(zh_clean), e + 2)]
        out.append({
            "code": "L_FUNC_STUTTER",
            "severity": "medium",
            "uid": entry["uid"],
            "file": entry["file"],
            "key": entry["key"],
            "detail": f"疑似虚词/助词叠字错别字「{m.group(0)}」（片段：{ctx}），请核对是否误输入",
        })
    return out

# --- 5. 跨片次级专名漂移 ---
TERM_DRIFT_COMMON_EN = frozenset({
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
    "chapter", "act", "part", "level", "stage", "quest", "mission", "event",
    "note", "tip", "warning", "error", "system", "player", "game", "menu",
    "back", "next", "continue", "cancel", "confirm", "close", "open", "save", "load",
    "yes", "no", "none", "all", "new", "old", "true", "false", "ok", "okay",
    "north", "south", "east", "west", "king", "queen", "lord", "lady", "sir",
    "captain", "master", "doctor", "father", "mother", "brother", "sister",
    "god", "gods", "heaven", "hell", "earth", "sun", "moon",
    "spring", "summer", "autumn", "winter", "well", "good", "great", "please", "thank", "thanks",
}) | prescan.LEAD_WORDS

EN_TITLE_PREFIXES = frozenset({
    "mr", "mrs", "ms", "miss", "dr", "st", "sir", "lord", "lady", "king", "queen",
    "prince", "princess", "duke", "duchess", "baron", "baroness", "count", "countess",
    "captain", "capt", "commander", "cmdr", "general", "gen", "colonel", "col",
    "major", "sergeant", "sgt", "lieutenant", "lt", "professor", "prof", "master",
    "mistress", "doctor", "father", "mother", "brother", "sister", "uncle", "aunt",
    "elder", "chief", "saint", "emperor", "empress", "admiral", "mayor", "governor",
    "sheriff", "inspector", "detective", "officer", "marshal", "archmage",
})
TERM_FIRST_WORD_RE = re.compile(r"[a-z0-9\u00c0-\u024f]+")
PASS_C_EDGE_GLUE = frozenset(
    "跟同替帮找见看听问说答喊笑请陪等离抵到去来回进出朝往拿带给向从对把被在和与或"
    "是有没不要会能已正刚像似如比连并先再仍曾称呼唤寻访拜"
)
ZH_TITLE_SUFFIXES: tuple[str, ...] = tuple(sorted((
    "夫人", "女士", "小姐", "先生", "大人", "阁下", "爵士", "勋爵", "女爵", "领主",
    "公爵", "伯爵", "男爵", "王子", "公主", "国王", "王后", "陛下", "殿下",
    "队长", "船长", "团长", "长官", "教授", "博士", "医生", "神父", "修女", "牧师",
    "长老", "大师", "师傅", "师父", "老爷", "少爷", "姑娘", "大叔", "大婶", "阿姨",
    "兄", "弟", "姐", "妹", "叔", "伯", "婶", "姨", "爷", "奶", "哥",
), key=len, reverse=True))
ZH_TITLE_PREFIXES: tuple[str, ...] = ("老", "小", "阿")
# 句首高频副词/连词/动词 + 独立主格 I（如 Like I / Sometimes I / When I）并非罗马数字专名
TERM_DRIFT_LEAD_BEFORE_I = frozenset({
    "like", "sometimes", "when", "while", "because", "if", "though", "although",
    "once", "until", "unless", "before", "after", "since", "maybe", "perhaps",
    "well", "now", "then", "so", "and", "but", "or", "yet", "still", "just",
    "even", "only", "actually", "honestly", "basically", "usually", "normally",
    "here", "there", "where", "why", "how", "what", "who", "that", "this",
    "whatever", "whenever", "wherever", "wait", "guess", "wish", "hope",
    "think", "know", "mean", "swear", "promise", "bet", "wonder", "sure",
})
# 极少数 2 字中文文化穿越词在口语/时间词里易发生边界碰撞，需上下文正则守卫
WORLDVIEW_TERM_REGEX_OVERRIDES: dict[str, str] = {
    "如来": r"(?<![不假突犹比譬])如来(?![得临袭])",
    "月老": r"(?<![个上本每几多半整岁])月老(?![妈爸婆公人师板头太虎鼠鹰旧化去是早远大小实练])",
}

# --- 6. 可选 --worldview non-cn 文化穿越词精选词表（高确信中式历史人物/神话仙佛/古诗名句，避开通用成语）---
NON_CN_ANACHRONISM_TERMS: tuple[str, ...] = (
    # 中国历史人物与专名
    "曹操", "诸葛亮", "刘备", "关羽", "张飞", "吕布", "周瑜", "司马懿",
    "秦始皇", "汉武帝", "唐太宗", "武则天", "康熙", "乾隆", "慈禧",
    "孔子", "孟子", "庄子", "屈原", "项羽", "韩信", "岳飞", "包青天", "包拯", "和珅",
    "李白", "杜甫", "苏轼", "鲁迅",
    # 中国神话/佛道仙佛与四大名著人物
    "阎王", "阎罗王", "孟婆", "孟婆汤", "玉皇大帝", "玉帝", "王母娘娘", "太上老君",
    "哪吒", "二郎神", "观音菩萨", "如来佛祖", "如来",
    "孙悟空", "齐天大圣", "唐僧", "猪八戒", "沙僧", "沙悟净", "白骨精", "牛魔王",
    "林黛玉", "贾宝玉", "武松", "潘金莲",
    "黑白无常", "牛头马面", "城隍", "土地公", "土地爷", "月老", "财神爷", "灶王爷",
    "雷公电母", "东海龙王", "奈何桥", "十八层地狱",
    # 中国古诗词名句
    "举头望明月", "低头思故乡", "床前明月光", "春风又绿江南岸",
    "白日依山尽", "黄河入海流", "欲穷千里目", "更上一层楼",
    "清明时节雨纷纷", "路漫漫其修远兮", "人生自古谁无死", "留取丹心照汗青",
    "问君能有几多愁", "恰似一江春水向东流", "大漠孤烟直", "长河落日圆",
    "春眠不觉晓", "处处闻啼鸟", "明月几时有", "把酒问青天",
    "但愿人长久", "千里共婵娟", "天生我材必有用", "千金散尽还复来",
    # 明显中式朝代/地理/制度/传统节日穿越词
    "紫禁城", "万里长城", "兵马俑", "少林寺", "武当山", "峨眉山",
    "梁山泊", "水泊梁山", "桃花源记", "科举", "状元郎", "八股文",
    "端午节", "中秋节", "清明节", "除夕夜",
)


def _resolve_entry_file(row: Row, file_map: dict[int, str], fallback: str) -> str:
    resolved = packs.resolve_file_name(row, file_map)
    return fallback if resolved == "unknown_file" else resolved


PARATRANZ_ROW_HINT_KEYS = ("fileId", "project", "stage", "createdAt", "updatedAt", "version", "file")


def _row_uid(row: Row, fallback_index: int) -> str:
    # ParaTranz 原生导出的 `uid` 是译员用户 ID，`id` 才是词条主键；
    # 若直接优先取 `uid`，会把同一译员的多条词条静默塌缩为 1 条。
    if row.get("id") is not None:
        raw_uid = row.get("uid")
        if (
            raw_uid is None
            or any(k in row for k in PARATRANZ_ROW_HINT_KEYS)
            or (isinstance(raw_uid, int) and not isinstance(raw_uid, bool))
        ):
            return str(row["id"])
    if row.get("uid") is not None:
        return str(row["uid"])
    if row.get("id") is not None:
        return str(row["id"])
    return f"row_{fallback_index:05d}"


def load_entries_from_packs(
    packs_dir: Path,
    trans_dir: Path,
    allow_partial: bool = False,
) -> list[Row]:
    index_path = packs_dir / "index.json"
    index = packs.load_json(index_path) if index_path.exists() else {}
    pack_files = qa_check.pack_paths(packs_dir, index)
    if not pack_files:
        raise FileNotFoundError(f"目录中未找到 pack_*.json：{packs_dir}")

    entries: list[Row] = []
    missing_packs: list[str] = []
    for pf in pack_files:
        pack = packs.load_json(pf)
        pack_id = str(pack.get("pack_id") or pf.stem)
        tf = qa_check.find_trans_file(trans_dir, pack_id)
        if tf is None:
            missing_packs.append(pack_id)
            continue
        trans_map = qa_check.parse_translation_payload(tf)
        for item in pack.get("items") or []:
            uid = str(item["uid"])
            if uid not in trans_map:
                continue
            entries.append({
                "uid": uid,
                "key": str(item.get("key") or uid),
                "file": str(item.get("file") or "unknown_file"),
                "original": str(item.get("original") or ""),
                "translation": str(trans_map[uid] or ""),
                "context": str(item.get("context") or "").strip(),
                "speaker": str(item.get("speaker") or item.get("locutor") or "").strip(),
                "pack_id": pack_id,
            })

    if missing_packs and not allow_partial:
        raise FileNotFoundError(f"缺少译文包：{', '.join(missing_packs)}（如只检查已完成包请加 --allow-partial）")
    return entries


def _extract_json_container(
    data: Any,
    *,
    json_key: str | None = None,
    path: Path | None = None,
    allow_fallback_if_missing: bool = False,
) -> tuple[str, Any]:
    """解析 JSON 顶层结构，返回 ('rows', list[Row]) 或 ('trans_map', dict[str, str|None])。"""
    label = str(path) if path is not None else "<json>"
    if json_key:
        if not isinstance(data, dict):
            if allow_fallback_if_missing and isinstance(data, list):
                return "rows", [x for x in data if isinstance(x, dict)]
            raise ValueError(f"指定了 --json-key {json_key!r}，但顶层不是 JSON 对象：{label}")
        if json_key in data:
            container = data[json_key]
            if isinstance(container, list):
                return "rows", [x for x in container if isinstance(x, dict)]
            if isinstance(container, dict):
                if all(isinstance(v, dict) for v in container.values()):
                    rows: list[Row] = []
                    for k, v in container.items():
                        row_copy = dict(v)
                        if row_copy.get("uid") is None and row_copy.get("id") is None:
                            row_copy["uid"] = str(k)
                        rows.append(row_copy)
                    return "rows", rows
                if all(isinstance(v, (str, type(None))) for v in container.values()):
                    return "trans_map", container
            raise ValueError(f"文件 {label} 中 --json-key {json_key!r} 对应的值不是对象数组或映射")
        if not allow_fallback_if_missing:
            raise ValueError(f"文件 {label} 中不存在指定的 --json-key {json_key!r}")

    if isinstance(data, list):
        return "rows", [x for x in data if isinstance(x, dict)]

    if isinstance(data, dict):
        for k in DEFAULT_CONTAINER_KEYS:
            if isinstance(data.get(k), list):
                return "rows", [x for x in data[k] if isinstance(x, dict)]
        if isinstance(data.get("translations"), dict):
            return "trans_map", data["translations"]
        for k in ("entries", "units", "strings", "terms"):
            v = data.get(k)
            if isinstance(v, dict) and v and all(isinstance(item, dict) for item in v.values()):
                rows = []
                for item_k, item_v in v.items():
                    row_copy = dict(item_v)
                    if row_copy.get("uid") is None and row_copy.get("id") is None:
                        row_copy["uid"] = str(item_k)
                    rows.append(row_copy)
                return "rows", rows
        if all(isinstance(v, (str, type(None))) for v in data.values()):
            return "trans_map", data

    raise ValueError(f"无法识别的 JSON 结构：{label}")


def _load_official_aliases(raw_paths: list[str]) -> set[str]:
    """加载官方术语表（兼容 results/items/data/value/strings/units/entries/terms 容器键）。"""
    aliases: set[str] = set()
    if not raw_paths:
        return aliases
    for path in packs.expand_input_paths(raw_paths, skip_meta_in_dir=False):
        kind, payload = _extract_json_container(packs.load_json(path), path=path)
        if kind != "rows":
            continue
        for row in payload:
            aliases.update(prescan.identity(a) for a in packs.normalize_term_aliases(row, min_length=1))
            if row.get("aliases"):
                extra = packs.normalize_term_aliases({"variants": row["aliases"]})
                aliases.update(prescan.identity(a) for a in extra)
    return aliases


def load_entries_from_strings(
    raw_paths: list[str],
    source_paths: list[str] | None = None,
    files_path: Path | None = None,
    json_key: str | None = None,
) -> list[Row]:
    file_map = packs.build_file_map(files_path)
    source_by_uid: dict[str, tuple[Row, str]] = {}
    if source_paths:
        src_files = packs.expand_input_paths(source_paths)
        idx = 0
        for sf in src_files:
            kind, payload = _extract_json_container(
                packs.load_json(sf),
                json_key=json_key,
                path=sf,
                allow_fallback_if_missing=True,
            )
            if kind != "rows":
                raise ValueError(f"--source-strings 需要对象数组结构：{sf}")
            for row in payload:
                idx += 1
                uid = _row_uid(row, idx)
                source_by_uid.setdefault(uid, (row, sf.name))

    input_files = packs.expand_input_paths(raw_paths)
    entries: list[Row] = []
    seen_uids: set[str] = set()
    seen_fallback: set[tuple[str, str]] = set()
    seq = 0

    for path in input_files:
        data = packs.load_json(path)
        kind, payload = _extract_json_container(data, json_key=json_key, path=path)
        if kind == "trans_map":
            for raw_uid, raw_zh in payload.items():
                uid = str(raw_uid)
                if uid in seen_uids:
                    continue
                seen_uids.add(uid)
                src_row, src_fname = source_by_uid.get(uid, ({}, path.name))
                entries.append({
                    "uid": uid,
                    "key": str(src_row.get("key") or uid),
                    "file": _resolve_entry_file(src_row, file_map, src_fname),
                    "original": str(src_row.get("original") or src_row.get("source") or src_row.get("en") or src_row.get("term") or ""),
                    "translation": "" if raw_zh is None else str(raw_zh),
                    "context": str(src_row.get("context") or "").strip(),
                    "speaker": str(src_row.get("speaker") or src_row.get("locutor") or "").strip(),
                    "pack_id": "",
                })
            continue

        for row in payload:
            seq += 1
            has_id = row.get("uid") is not None or row.get("id") is not None
            uid = _row_uid(row, seq)
            if has_id:
                if uid in seen_uids:
                    continue
                seen_uids.add(uid)
            else:
                fb = (
                    str(row.get("key") or ""),
                    str(row.get("original") or row.get("source") or row.get("en") or row.get("term") or ""),
                )
                if fb in seen_fallback:
                    continue
                seen_fallback.add(fb)
            entries.append({
                "uid": uid,
                "key": str(row.get("key") or uid),
                "file": _resolve_entry_file(row, file_map, path.name),
                "original": str(row.get("original") or row.get("source") or row.get("en") or row.get("term") or ""),
                "translation": str(row.get("translation") or row.get("target") or row.get("zh") or ""),
                "context": str(row.get("context") or "").strip(),
                "speaker": str(row.get("speaker") or row.get("locutor") or "").strip(),
                "pack_id": "",
            })

    return entries


def compile_lint_voices(path: Path | None) -> list[Row]:
    if not path:
        return []
    cards = packs.load_json(path)
    if not isinstance(cards, list):
        raise ValueError(f"{path}：角色声音卡须为 JSON 数组。")
    compiled: list[Row] = []
    for raw in cards:
        if not isinstance(raw, dict):
            continue
        aliases_raw = raw.get("aliases") or []
        if isinstance(aliases_raw, str):
            aliases = [aliases_raw]
        else:
            aliases = [str(a) for a in aliases_raw if str(a).strip()]
        names = [str(x).strip() for x in (raw.get("name"), raw.get("zh"), *aliases) if x and str(x).strip()]
        exact_names = {n.casefold() for n in names}

        alternatives = [
            r"[ \t_]+".join(re.escape(part) for part in re.split(r"[ \t_]+", n))
            for n in names
        ]
        token_re = (
            re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(alternatives) + r")(?![A-Za-z0-9])", re.IGNORECASE)
            if alternatives
            else None
        )

        match_spec = raw.get("speaker_match")
        custom_res: list[re.Pattern[str]] = []
        if isinstance(match_spec, str) and match_spec.strip():
            custom_res.append(re.compile(match_spec, re.IGNORECASE))
        elif isinstance(match_spec, list):
            for pat in match_spec:
                if isinstance(pat, str) and pat.strip():
                    custom_res.append(re.compile(pat, re.IGNORECASE))

        forbidden_raw = raw.get("forbidden_terms") or []
        forbidden = [str(t) for t in forbidden_raw if isinstance(t, str) and t.strip()]

        compiled.append({
            "name": str(raw.get("name") or raw.get("zh") or "").strip(),
            "zh": str(raw.get("zh") or "").strip(),
            "exact_names": exact_names,
            "token_re": token_re,
            "custom_res": custom_res,
            "forbidden_terms": forbidden,
            "disallow_nin": bool(raw.get("disallow_nin", False)),
            "require_self_pronoun": str(raw.get("require_self_pronoun") or "").strip(),
            "preferred_pronoun": str(raw.get("preferred_pronoun") or "").strip(),
        })
    return compiled


def _match_cards_in_text(text: str, voices: list[Row], *, allow_token_fallback: bool = True) -> list[Row]:
    t = text.strip()
    if not t:
        return []
    low = t.casefold()
    exact_hits = [v for v in voices if low in v["exact_names"]]
    if exact_hits:
        return exact_hits
    custom_hits = [v for v in voices if any(rx.search(t) for rx in v["custom_res"])]
    if custom_hits:
        return custom_hits
    if allow_token_fallback:
        return [v for v in voices if v["token_re"] is not None and v["token_re"].search(t)]
    return []


def attribute_speaker(entry: Row, orig_clean: str, voices: list[Row]) -> Row | None:
    if not voices:
        return None

    # 1. 显式 speaker / locutor 字段
    explicit = entry.get("speaker") or ""
    if explicit:
        hits = _match_cards_in_text(explicit, voices, allow_token_fallback=True)
        if len(hits) == 1:
            return hits[0]

    # 2. context 显式标注（speaker: X / locutor: X / [X]）或唯一词元命中
    ctx = entry.get("context") or ""
    if ctx:
        for tag_re in (CTX_SPEAKER_RE, CTX_BRACKET_RE):
            m = tag_re.search(ctx)
            if m:
                hits = _match_cards_in_text(m.group(1), voices, allow_token_fallback=True)
                if len(hits) == 1:
                    return hits[0]
        hits = _match_cards_in_text(ctx, voices, allow_token_fallback=True)
        if len(hits) == 1:
            return hits[0]

    # 3. key 匹配（自定义 speaker_match 优先，其次边界分隔符整词唯一命中）
    key = entry.get("key") or ""
    if key:
        custom_hits = [v for v in voices if any(rx.search(key) for rx in v["custom_res"])]
        if len(custom_hits) == 1:
            return custom_hits[0]
        token_hits = [v for v in voices if v["token_re"] is not None and v["token_re"].search(key)]
        if len(token_hits) == 1:
            return token_hits[0]

    # 4. 原文行首发言前缀（Name: ...）
    m_orig = ORIG_SPEAKER_RE.match(orig_clean.strip())
    if m_orig:
        hits = _match_cards_in_text(m_orig.group(1), voices, allow_token_fallback=False)
        if len(hits) == 1:
            return hits[0]

    return None


def load_custom_rules(path: Path | None) -> Row:
    if not path:
        return {}
    data = packs.load_json(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path}：自定义规则文件须为 JSON 对象。")
    return data


def _build_phrase_regex(phrases: list[str]) -> re.Pattern[str] | None:
    cleaned = sorted({p.strip() for p in phrases if p and p.strip()}, key=len, reverse=True)
    if not cleaned:
        return None
    parts = [r"\b" + r"\s+".join(re.escape(tok) for tok in p.split()) + r"\b" for p in cleaned]
    return re.compile("(?:" + "|".join(parts) + ")", re.IGNORECASE)


def _sentence_count(text: str) -> int:
    stripped = EN_ABBREV_RE.sub("ABBR", text)
    stripped = stripped.replace("...", " ").replace("…", " ")
    segs = [s for s in SENT_SPLIT_RE.split(stripped) if ASCII_ALNUM_RE.search(s)]
    return max(1, len(segs)) if ASCII_ALNUM_RE.search(stripped) else 0


def _strip_italic_stage_directions(text: str) -> str:
    """剔除大小写不敏感的 <i>...</i> 舞台说明片段，防角色声线/禁词误报。"""
    return ITALIC_STAGE_DIR_RE.sub(" ", text or "")


def _check_voice(
    entry: Row,
    orig_clean: str,
    zh_clean: str,
    voice: Row,
) -> list[Row]:
    orig_clean = qa_check.strip_marks_and_urls(_strip_italic_stage_directions(orig_clean)) if "<" in orig_clean or "&lt;" in orig_clean else orig_clean
    zh_clean = qa_check.strip_marks_and_urls(_strip_italic_stage_directions(zh_clean)) if "<" in zh_clean or "&lt;" in zh_clean else zh_clean
    findings: list[Row] = []
    flagged_nin = False
    speaker_name = voice["name"] or voice["zh"] or "unknown"

    for term in voice["forbidden_terms"]:
        if term in zh_clean:
            findings.append({
                "code": "L_VOICE_FORBIDDEN",
                "severity": "high",
                "uid": entry["uid"],
                "file": entry["file"],
                "key": entry["key"],
                "speaker": speaker_name,
                "detail": f"角色「{speaker_name}」台词出现禁用词「{term}」",
            })

    if voice["disallow_nin"] and "您" in zh_clean:
        flagged_nin = True
        findings.append({
            "code": "L_VOICE_HONORIFIC",
            "severity": "medium",
            "uid": entry["uid"],
            "file": entry["file"],
            "key": entry["key"],
            "speaker": speaker_name,
            "detail": f"角色「{speaker_name}」声线禁止使用敬称「您」",
        })

    req_self = voice["require_self_pronoun"]
    if req_self and req_self != "我":
        has_src_fp = (not orig_clean.strip()) or bool(EN_FIRST_PERSON_RE.search(orig_clean))
        if has_src_fp and ZH_GENERIC_WO_RE.search(zh_clean) and req_self not in zh_clean:
            findings.append({
                "code": "L_VOICE_HONORIFIC",
                "severity": "medium",
                "uid": entry["uid"],
                "file": entry["file"],
                "key": entry["key"],
                "speaker": speaker_name,
                "detail": f"角色「{speaker_name}」约定自称「{req_self}」，但译文使用了通用「我」",
            })

    pref = voice["preferred_pronoun"]
    if pref == "您":
        if ZH_NI_RE.search(zh_clean) and "您" not in zh_clean:
            findings.append({
                "code": "L_VOICE_HONORIFIC",
                "severity": "medium",
                "uid": entry["uid"],
                "file": entry["file"],
                "key": entry["key"],
                "speaker": speaker_name,
                "detail": f"角色「{speaker_name}」约定第二人称敬称「您」，但译文使用了「你」",
            })
    elif pref == "你" and not flagged_nin and "您" in zh_clean:
        flagged_nin = True
        findings.append({
            "code": "L_VOICE_HONORIFIC",
            "severity": "medium",
            "uid": entry["uid"],
            "file": entry["file"],
            "key": entry["key"],
            "speaker": speaker_name,
            "detail": f"角色「{speaker_name}」约定第二人称「你」，但译文出现了「您」",
        })
    elif pref in ZH_FIRST_PERSON_PRONOUNS and pref != req_self:
        has_src_fp = (not orig_clean.strip()) or bool(EN_FIRST_PERSON_RE.search(orig_clean))
        if has_src_fp and ZH_GENERIC_WO_RE.search(zh_clean) and pref not in zh_clean:
            findings.append({
                "code": "L_VOICE_HONORIFIC",
                "severity": "medium",
                "uid": entry["uid"],
                "file": entry["file"],
                "key": entry["key"],
                "speaker": speaker_name,
                "detail": f"角色「{speaker_name}」偏好自称「{pref}」，但译文使用了「我」",
            })

    return findings


def _check_negation(
    entry: Row,
    orig_clean: str,
    zh_clean: str,
    exempt_re: re.Pattern[str] | None,
) -> Row | None:
    if not orig_clean.strip() or not CJK_RE.search(zh_clean):
        return None
    if not _is_latin_source(orig_clean):
        return None
    orig_norm = orig_clean.replace("’", "'").replace("‘", "'")
    wcount = packs.word_count(orig_norm)
    if wcount == 0 or wcount > 35:
        return None
    if _sentence_count(orig_norm) > 2:
        return None

    masked = exempt_re.sub(" ", orig_norm) if exempt_re is not None else orig_norm
    masked = EN_TAG_QUESTION_RE.sub(" ", masked)
    if "?" in orig_norm:
        masked = EN_RHETORICAL_LEAD_Q_RE.sub(" ", masked)
        masked = EN_CANT_YOU_Q_RE.sub(" ", masked)

    hits = [m.group(0) for m in EN_NEG_RE.finditer(masked)]
    if not hits:
        return None
    # 英文双重否定（如 never ... without）在中文常自然转译为肯定句，豁免防误报
    lower_hits = {h.lower() for h in hits}
    if "without" in lower_hits and len(hits) >= 2:
        return None
    if ZH_NEG_RE.search(zh_clean):
        return None
    return {
        "code": "L_NEGATION_MISMATCH",
        "severity": "low",
        "uid": entry["uid"],
        "file": entry["file"],
        "key": entry["key"],
        "detail": f"原文含显式否定词 {sorted(set(hits))}，但译文未检出任何中文否定线索，疑似极性译反或漏否定",
    }


def _check_translationese(
    entry: Row,
    zh_clean: str,
) -> Row | None:
    if not CJK_RE.search(zh_clean):
        return None

    matched_notes: list[str] = []
    for label, pat in TRANSLATIONESE_PATTERNS:
        m = pat.search(zh_clean)
        if m:
            matched_notes.append(f"{label}（{m.group(0)}）")

    for clause in CLAUSE_SPLIT_RE.split(zh_clean):
        c = clause.strip()
        if c and len(c) <= 24 and c.count("的") >= 4:
            matched_notes.append(f"短分句连用 {c.count('的')} 个「的」（{c}）")
            break

    if not matched_notes:
        return None
    return {
        "code": "L_TRANSLATIONESE",
        "severity": "low",
        "uid": entry["uid"],
        "file": entry["file"],
        "key": entry["key"],
        "detail": "疑似翻译腔：" + "；".join(matched_notes[:3]),
    }


def _clean_short_title_zh(zh_clean: str) -> str:
    s = re.sub(r"\s+", "", zh_clean).strip("[]【】\"“”'‘’《》/ ")
    if not (2 <= len(s) <= 16):
        return ""
    if re.search(r"[，。！？；：,.!?;:]", s):
        return ""
    if not CJK_RE.search(s):
        return ""
    return s


def _candidate_cjk_spans(zh_clean: str, stopwords: frozenset[str]) -> set[str]:
    spans: set[str] = set()
    for run in CJK_RUN_RE.findall(zh_clean):
        m = len(run)
        for length in range(2, min(7, m + 1)):
            for i in range(m - length + 1):
                g = run[i : i + length]
                if g in stopwords or len(set(g)) == 1:
                    continue
                if g[0] in EDGE_PARTICLES or g[-1] in EDGE_PARTICLES:
                    continue
                spans.add(g)
    return spans


def _shares_meaningful_overlap(a: str, b: str) -> bool:
    return a in b or b in a


def _strip_en_title_prefix(name: str) -> str:
    """剥离英文专名前置头衔（如 Lady Eleanor Vance -> Eleanor Vance）。"""
    words = name.split()
    while len(words) >= 2:
        head = words[0].rstrip(".").casefold()
        if head in EN_TITLE_PREFIXES:
            rest = words[1:]
            if any(prescan.identity(w) not in TERM_DRIFT_COMMON_EN for w in rest):
                words = rest
                continue
        break
    return " ".join(words)


def _strip_zh_title_and_glue(span: str) -> str:
    """剥离中文专名两端的虚字/动词粘连与常见称谓头衔，保留至少 2 字核心词干。"""
    s = span
    changed = True
    while changed and len(s) > 2:
        changed = False
        if len(s) > 2 and s[0] in PASS_C_EDGE_GLUE:
            s = s[1:]
            changed = True
        if len(s) > 2 and s[-1] in PASS_C_EDGE_GLUE:
            s = s[:-1]
            changed = True
        for suf in ZH_TITLE_SUFFIXES:
            if len(s) - len(suf) >= 2 and s.endswith(suf):
                s = s[: -len(suf)]
                changed = True
                break
        for pref in ZH_TITLE_PREFIXES:
            if len(s) - len(pref) >= 2 and s.startswith(pref):
                s = s[len(pref) :]
                changed = True
                break
    return s


def _build_longest_span_term_index(
    terms: dict[str, tuple[str, bool, bool]],
) -> dict[str, list[tuple[str, bool, bool, re.Pattern[str]]]]:
    """按首词索引待匹配术语（value=(surface, is_official, is_slash)），同桶按长度降序预排。"""
    buckets: dict[str, list[tuple[int, str, bool, bool, re.Pattern[str]]]] = defaultdict(list)
    wb = qa_check.WORD_BOUNDARY_CHARS
    for tok, (surface, is_official, is_slash) in terms.items():
        m_first = TERM_FIRST_WORD_RE.search(tok)
        if not m_first:
            continue
        first_word = m_first.group(0)
        parts = [re.escape(p) for p in surface.split()]
        if not parts:
            continue
        body = r"\s+".join(parts)
        if is_slash:
            pat = re.compile(rf"/{body}/|(?<![{wb}]){body}(?![{wb}])", re.IGNORECASE)
        else:
            pat = re.compile(rf"(?<![{wb}]){body}(?![{wb}])", re.IGNORECASE)
        buckets[first_word].append((len(tok), tok, is_official, is_slash, pat))

    index: dict[str, list[tuple[str, bool, bool, re.Pattern[str]]]] = {}
    for first_word, items in buckets.items():
        items.sort(key=lambda x: (-x[0], x[1]))
        index[first_word] = [(tok, is_off, is_sl, pat) for _, tok, is_off, is_sl, pat in items]
    return index


def _match_longest_non_overlapping_terms(
    orig_clean: str,
    term_index: dict[str, list[tuple[str, bool, bool, re.Pattern[str]]]],
) -> set[str]:
    """首词预筛 + 按长度降序 + 已覆盖 span 掩码去重，防止短专名嵌套在长专名或官方术语内重复命中。"""
    entry_words = set(TERM_FIRST_WORD_RE.findall(orig_clean.casefold()))
    candidates: list[tuple[int, str, bool, bool, re.Pattern[str]]] = []
    seen_toks: set[str] = set()
    for w in entry_words:
        bucket = term_index.get(w)
        if not bucket:
            continue
        for tok, is_off, is_sl, pat in bucket:
            if tok not in seen_toks:
                seen_toks.add(tok)
                candidates.append((len(tok), tok, is_off, is_sl, pat))
    if not candidates:
        return set()

    # 长术语优先；等长时官方术语优先，确保官方长专名先覆盖区间
    candidates.sort(key=lambda x: (-x[0], not x[2], x[1]))
    covered = [False] * len(orig_clean)
    matched: set[str] = set()
    for _, tok, is_off, is_sl, pat in candidates:
        for m in pat.finditer(orig_clean):
            s, e = m.span()
            if s >= e or any(covered[s:e]):
                continue
            if not is_off and not is_sl and not orig_clean[s].isupper():
                continue
            for idx in range(s, e):
                covered[idx] = True
            if not is_off:
                matched.add(tok)
    return matched


def _detect_term_drift(
    entries: list[Row],
    official_aliases: set[str],
    ignored_entities: set[str],
    stopwords: frozenset[str],
) -> list[Row]:
    """跨文件/跨分片未登记次级专名漂移检测（Pass A 短标题直接冲突 + Pass B 短标题与正文缺失 + Pass C 纯正文共识冲突）。"""
    lowercase_counts: Counter[str] = Counter()
    mid_caps_counts: Counter[str] = Counter()
    mid_caps_spelling: dict[str, str] = {}
    slash_tokens: set[str] = set()
    canonical_spelling: dict[str, str] = {}
    cand_entry_counts: Counter[str] = Counter()

    # 阶段 1：统计全语料词频与候选未登记实体（仅对拉丁语系原文执行，避免非拉丁原文盲跑）
    entry_cleaned: list[tuple[Row, str, str]] = []
    for entry in entries:
        orig_clean = qa_check.strip_marks_and_urls(entry["original"])
        zh_clean = qa_check.strip_marks_and_urls(entry["translation"])
        if not orig_clean.strip() or not CJK_RE.search(zh_clean):
            continue
        if not _is_latin_source(orig_clean):
            continue
        entry_cleaned.append((entry, orig_clean, zh_clean))
        for m in prescan.WORD_RE.finditer(orig_clean):
            w = re.sub(r"['’]s$", "", m.group(0))
            if w.islower():
                lowercase_counts[prescan.identity(w)] += 1
            elif w[0].isupper():
                pos = m.start() - 1
                while pos >= 0 and orig_clean[pos] in " \t\u00a0":
                    pos -= 1
                if pos >= 0 and orig_clean[pos] not in prescan.SENTENCE_BREAKS:
                    wid = prescan.identity(w)
                    mid_caps_counts[wid] += 1
                    mid_caps_spelling.setdefault(wid, w)
        slash_tokens.update(prescan.identity(m["slash"]) for m in prescan.SLASH_RE.finditer(orig_clean))

        seen_raw: set[str] = set()
        for name in prescan.entities(orig_clean, official_aliases):
            raw_tok = prescan.identity(name)
            if raw_tok in official_aliases or raw_tok in ignored_entities or raw_tok in TERM_DRIFT_COMMON_EN:
                continue
            stripped_name = _strip_en_title_prefix(name)
            tok = prescan.identity(stripped_name)
            if tok in official_aliases or tok in ignored_entities or tok in TERM_DRIFT_COMMON_EN:
                continue
            words = tok.split()
            if len(words) > 4:
                continue
            if len(words) == 2 and words[1] == "i" and (words[0] in TERM_DRIFT_COMMON_EN or words[0] in TERM_DRIFT_LEAD_BEFORE_I):
                continue
            if len(words) > 1 and all(w in TERM_DRIFT_COMMON_EN for w in words):
                continue
            if tok not in seen_raw:
                seen_raw.add(tok)
                cand_entry_counts[tok] += 1
                canonical_spelling.setdefault(tok, stripped_name)

    # 过滤单次偶发短语（如句首动词+人名）与低置信单词，构造首词索引 + 最长 span 覆盖匹配器
    term_catalog: dict[str, tuple[str, bool, bool]] = {}
    for off in official_aliases:
        if off:
            term_catalog[off] = (off, True, False)
    for tok, cnt in cand_entry_counts.items():
        if tok in term_catalog or cnt < 2:
            continue
        words = tok.split()
        if len(words) == 1:
            if tok not in slash_tokens and not (
                mid_caps_counts[tok] >= 2 and mid_caps_counts[tok] > lowercase_counts[tok]
            ):
                continue
        term_catalog[tok] = (canonical_spelling[tok], False, tok in slash_tokens)
    # 补充句中高频大写单字专名（防止其仅出现在不同句首动词后而被偶发二词短语漏掉）
    for wid, mcnt in mid_caps_counts.items():
        if wid in term_catalog or wid in official_aliases or wid in ignored_entities:
            continue
        if wid in TERM_DRIFT_COMMON_EN or wid in EN_TITLE_PREFIXES:
            continue
        if mcnt >= 2 and mcnt > lowercase_counts[wid]:
            canonical_spelling.setdefault(wid, mid_caps_spelling[wid])
            term_catalog[wid] = (canonical_spelling[wid], False, wid in slash_tokens)

    term_index = _build_longest_span_term_index(term_catalog)

    # 决定分片维度：若存在多个 pack_id 则按 pack_id，否则按 file
    pack_ids = {e.get("pack_id", "") for e, _, _ in entry_cleaned if e.get("pack_id")}
    use_pack_shard = len(pack_ids) >= 2

    all_entry_spans: dict[str, set[str]] = {}
    span_doc_freq: Counter[str] = Counter()
    total_docs = len(entry_cleaned)
    entity_mentions: dict[str, list[tuple[str, Row, str, str]]] = defaultdict(list)
    entry_entities: dict[str, set[str]] = {}

    for entry, orig_clean, zh_clean in entry_cleaned:
        shard = entry.get("pack_id") or entry.get("file", "") if use_pack_shard else entry.get("file", "")
        spans = _candidate_cjk_spans(zh_clean, stopwords)
        all_entry_spans[entry["uid"]] = spans
        for sp in spans:
            span_doc_freq[sp] += 1

        matched_toks = _match_longest_non_overlapping_terms(orig_clean, term_index)
        entry_entities[entry["uid"]] = matched_toks
        for tok in matched_toks:
            entity_mentions[tok].append((shard, entry, orig_clean, zh_clean))

    # 预计算各单/多词实体的全局核心共识片段（用于 Pass C 防短词干误吸收共现长名译文或全名拆件假阳性）
    entity_global_cores: dict[str, set[str]] = defaultdict(set)
    for tok, mentions in entity_mentions.items():
        if len(mentions) < 2:
            continue
        cnt_all: Counter[str] = Counter()
        for _, entry, _, _ in mentions:
            for sp in all_entry_spans.get(entry["uid"], ()):
                cnt_all[sp] += 1
        min_g = max(2, int(len(mentions) * 0.75 + 0.9999))
        for sp, h in cnt_all.items():
            if h >= min_g:
                entity_global_cores[tok].add(_strip_zh_title_and_glue(sp))

    findings: list[Row] = []

    for tok in sorted(entity_mentions):
        mentions = entity_mentions[tok]
        shards = {sh for sh, _, _, _ in mentions}
        if len(shards) < 2:
            continue
        display_en = canonical_spelling[tok]

        # Pass A：短标题直接对齐（高精度）
        titles_by_zh: dict[str, list[tuple[str, str]]] = defaultdict(list)
        title_shards: set[str] = set()
        for shard, entry, orig_clean, zh_clean in mentions:
            short_en = prescan.short_name(orig_clean.strip("[]【】\"“”'‘’ "))
            if short_en and prescan.identity(_strip_en_title_prefix(short_en)) == tok:
                short_zh = _clean_short_title_zh(zh_clean)
                if short_zh:
                    titles_by_zh[short_zh].append((shard, entry["uid"]))
                    title_shards.add(shard)

        if len(titles_by_zh) >= 2:
            distinct_shards_covered = {sh for pairs in titles_by_zh.values() for sh, _ in pairs}
            if len(distinct_shards_covered) >= 2:
                summary_parts = [
                    f"「{zh}」（{', '.join(f'{sh}#{uid}' for sh, uid in pairs[:3])}）"
                    for zh, pairs in sorted(titles_by_zh.items(), key=lambda kv: (-len(kv[1]), kv[0]))
                ]
                findings.append({
                    "code": "L_TERM_DRIFT",
                    "severity": "medium",
                    "uid": "*",
                    "file": "",
                    "key": "",
                    "detail": f"未登记专名 `{display_en}` 跨分片短标题译名冲突：{' vs '.join(summary_parts)}",
                    "evidence": {
                        "entity": display_en,
                        "mode": "title_conflict",
                        "variants": {
                            zh: [{"shard": sh, "uid": uid} for sh, uid in pairs[:5]]
                            for zh, pairs in titles_by_zh.items()
                        },
                    },
                })
                continue

        # Pass B：短标题已定译 vs 其他分片短句中完全缺失该译名
        if len(titles_by_zh) == 1:
            ref_zh, ref_pairs = next(iter(titles_by_zh.items()))
            missing_in_other: list[tuple[str, str]] = []
            for shard, entry, orig_clean, zh_clean in mentions:
                if shard in title_shards:
                    continue
                if packs.word_count(orig_clean) <= 25 and ref_zh not in zh_clean:
                    missing_in_other.append((shard, entry["uid"]))
            if missing_in_other:
                ref_desc = ", ".join(f"{sh}#{uid}" for sh, uid in ref_pairs[:3])
                miss_desc = ", ".join(f"{sh}#{uid}" for sh, uid in missing_in_other[:3])
                findings.append({
                    "code": "L_TERM_DRIFT",
                    "severity": "medium",
                    "uid": "*",
                    "file": "",
                    "key": "",
                    "detail": f"未登记专名 `{display_en}` 在 {ref_desc} 译作「{ref_zh}」，但在跨分片条目 {miss_desc} 中未出现该译名",
                    "evidence": {
                        "entity": display_en,
                        "mode": "title_vs_sentence",
                        "reference": {"zh": ref_zh, "samples": [{"shard": sh, "uid": uid} for sh, uid in ref_pairs[:5]]},
                        "missing_in": [{"shard": sh, "uid": uid} for sh, uid in missing_in_other[:5]],
                    },
                })
                continue

        # Pass C：纯正文跨分片共识片段比对（每个分片至少 2 条提及；跳过 ≤2 字母极短单词如 Pa/Ma 避免单字译名误吸附共现词）
        tok_words = tok.split()
        if len(tok_words) == 1 and len(tok) <= 2:
            continue

        by_shard: dict[str, list[tuple[Row, str]]] = defaultdict(list)
        mention_uids: set[str] = set()
        for shard, entry, _, zh_clean in mentions:
            by_shard[shard].append((entry, zh_clean))
            mention_uids.add(entry["uid"])

        eligible_shards = {sh: rows for sh, rows in by_shard.items() if len(rows) >= 2}
        if len(eligible_shards) < 2:
            continue

        non_mention_total = max(0, total_docs - len(mention_uids))
        entity_span_freq: Counter[str] = Counter()
        for uid in mention_uids:
            for sp in all_entry_spans.get(uid, ()):
                entity_span_freq[sp] += 1

        # 收集与本实体在单分片内高频共现的其他独立实体已确立的核心译名，防被误吸附
        shard_consensus: dict[str, tuple[str, str, list[str]]] = {}
        shard_all_cores: dict[str, set[str]] = {}
        for shard, rows in eligible_shards.items():
            co_counts: Counter[str] = Counter()
            for entry, _ in rows:
                for other_tok in entry_entities.get(entry["uid"], ()):
                    if other_tok != tok:
                        co_counts[other_tok] += 1
            min_hits = max(2, int(len(rows) * 0.8 + 0.9999))
            borrowed_cores: set[str] = set()
            for other_tok, chits in co_counts.items():
                if chits >= min_hits and len(entity_mentions.get(other_tok, ())) > chits:
                    borrowed_cores.update(entity_global_cores.get(other_tok, ()))

            cnt = Counter()
            for entry, _ in rows:
                for sp in all_entry_spans.get(entry["uid"], ()):
                    cnt[sp] += 1
            candidates: list[tuple[int, int, int, str, str]] = []
            for sp, hits in cnt.items():
                if hits < min_hits:
                    continue
                other_docs = span_doc_freq[sp] - entity_span_freq[sp]
                if non_mention_total >= 5 and (other_docs / non_mention_total) >= 0.15:
                    continue
                core = _strip_zh_title_and_glue(sp)
                if len(core) < 2 or core in stopwords or core in borrowed_cores:
                    continue
                has_glue = int(sp[0] in PASS_C_EDGE_GLUE or sp[-1] in PASS_C_EDGE_GLUE or core != sp)
                candidates.append((hits, has_glue, len(core), core, sp))
            if candidates:
                candidates.sort(key=lambda x: (-x[0], x[1], -x[2], x[3], x[4]))
                _, _, _, best_core, best_sp = candidates[0]
                shard_consensus[shard] = (best_sp, best_core, [e["uid"] for e, _ in rows[:5]])
                shard_all_cores[shard] = {c_core for _, _, _, c_core, _ in candidates}

        # 多词人名/专名：收集其独立子词实体在语料中确立的译名核心，防全名在一章用姓、一章用名误报漂移
        component_cores: set[str] = set()
        if len(tok_words) >= 2:
            for w in tok_words:
                if w not in TERM_DRIFT_COMMON_EN and w in entity_global_cores:
                    component_cores.update(entity_global_cores[w])

        shard_list = sorted(shard_consensus)
        reported = False
        for i in range(len(shard_list)):
            if reported:
                break
            sh_a = shard_list[i]
            sp_a, core_a, uids_a = shard_consensus[sh_a]
            cores_a = shard_all_cores.get(sh_a, {core_a})
            for j in range(i + 1, len(shard_list)):
                sh_b = shard_list[j]
                sp_b, core_b, uids_b = shard_consensus[sh_b]
                cores_b = shard_all_cores.get(sh_b, {core_b})
                if sp_a == sp_b or core_a == core_b or _shares_meaningful_overlap(sp_a, sp_b) or _shares_meaningful_overlap(core_a, core_b):
                    continue
                # 若两分片的合资格共识候选里已存在独立于各自胜出长短语的一致核心译名
                # （例如某分片因同事件长重复句胜出而遮蔽了真实专名，但不放过 科文/柯文 共享子串 文 或 铁望要塞/铁守要塞 共享 要塞），不报假漂移
                shared_independent = [
                    c for c in (cores_a & cores_b)
                    if (c == core_a or set(c).isdisjoint(set(core_a)))
                    and (c == core_b or set(c).isdisjoint(set(core_b)))
                ]
                if shared_independent:
                    continue
                if component_cores and set(core_a).isdisjoint(set(core_b)) and (core_a in component_cores or core_b in component_cores):
                    continue
                a_in_b = any(sp_a in zh or core_a in zh for _, zh in eligible_shards[sh_b])
                b_in_a = any(sp_b in zh or core_b in zh for _, zh in eligible_shards[sh_a])
                if not a_in_b and not b_in_a:
                    findings.append({
                        "code": "L_TERM_DRIFT",
                        "severity": "medium",
                        "uid": "*",
                        "file": "",
                        "key": "",
                        "detail": (
                            f"未登记专名 `{display_en}` 跨分片译名疑似漂移："
                            f"{sh_a} 倾向「{core_a}」（uid {', '.join(uids_a[:3])}） vs "
                            f"{sh_b} 倾向「{core_b}」（uid {', '.join(uids_b[:3])}）"
                        ),
                        "evidence": {
                            "entity": display_en,
                            "mode": "sentence_consensus",
                            "shards": {
                                sh_a: {"candidate_zh": core_a, "sample_uids": uids_a},
                                sh_b: {"candidate_zh": core_b, "sample_uids": uids_b},
                            },
                        },
                    })
                    reported = True
                    break

    return findings


def lint_corpus(
    entries: list[Row],
    *,
    voices: list[Row] | None = None,
    term_paths: list[str] | None = None,
    custom_rules: Row | None = None,
    disabled_rules: set[str] | None = None,
    worldview: str = "default",
) -> dict[str, Any]:
    voices = voices or []
    rules = custom_rules or {}
    disabled = set(disabled_rules or set())
    for raw_code in rules.get("disable") or rules.get("disabled_rules") or []:
        if isinstance(raw_code, str) and raw_code.strip():
            disabled.add(raw_code.strip().upper())

    exemptions = rules.get("exemptions") or {}
    uid_rule_exemptions: dict[str, set[str]] = {
        str(uid): {str(c).strip().upper() for c in codes}
        for uid, codes in (exemptions.get("uid_rules") or {}).items()
        if isinstance(codes, list)
    }

    neg_exempt_phrases = list(DEFAULT_NEGATION_EXEMPTIONS) + [
        str(p) for p in (exemptions.get("negation_phrases") or []) if isinstance(p, str)
    ]
    neg_exempt_re = _build_phrase_regex(neg_exempt_phrases)

    cjk_span_stopwords = CJK_SPAN_STOPWORDS | {
        str(w).strip() for w in (exemptions.get("near_repeat_words") or []) if isinstance(w, str) and w.strip()
    }

    typo_variants: list[tuple[str, str]] = list(DEFAULT_TYPO_VARIANTS)
    for pair in rules.get("typo_variants") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            typo_variants.append((str(pair[0]), str(pair[1])))

    variant_pairs: list[tuple[str, str]] = list(DEFAULT_VARIANT_PAIRS)
    for pair in rules.get("variant_pairs") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            variant_pairs.append((str(pair[0]), str(pair[1])))

    custom_patterns: list[Row] = []
    for raw_pat in rules.get("forbidden_patterns") or rules.get("forbidden_regexes") or []:
        if isinstance(raw_pat, str) and raw_pat.strip():
            custom_patterns.append({
                "pattern": re.compile(raw_pat),
                "code": "L_CUSTOM_FORBIDDEN",
                "severity": "high",
                "message": f"命中自定义禁用规则：{raw_pat}",
                "scope": "translation",
                "file_re": None,
                "key_re": None,
            })
        elif isinstance(raw_pat, dict) and raw_pat.get("pattern"):
            sev = str(raw_pat.get("severity") or "high").lower()
            if sev not in ("high", "medium", "low"):
                sev = "high"
            custom_patterns.append({
                "pattern": re.compile(str(raw_pat["pattern"])),
                "code": str(raw_pat.get("code") or "L_CUSTOM_FORBIDDEN").strip().upper(),
                "severity": sev,
                "message": str(raw_pat.get("message") or f"命中自定义禁用规则：{raw_pat['pattern']}"),
                "scope": str(raw_pat.get("scope") or "translation").lower(),
                "file_re": re.compile(str(raw_pat["file_filter"]), re.IGNORECASE) if raw_pat.get("file_filter") else None,
                "key_re": re.compile(str(raw_pat["key_filter"]), re.IGNORECASE) if raw_pat.get("key_filter") else None,
            })

    official_aliases = _load_official_aliases(term_paths or [])
    ignored_drift_entities = {
        prescan.identity(str(x))
        for x in (exemptions.get("term_drift_ignore") or [])
        if isinstance(x, str) and x.strip()
    }

    worldview_re: re.Pattern[str] | None = None
    if worldview == "non-cn":
        wv_ignore = {str(w).strip() for w in (exemptions.get("worldview_ignore") or []) if isinstance(w, str) and w.strip()}
        wv_terms = [
            t for t in dict.fromkeys(
                list(NON_CN_ANACHRONISM_TERMS)
                + [str(w).strip() for w in (rules.get("worldview_terms") or []) if isinstance(w, str) and w.strip()]
            )
            if t not in wv_ignore
        ]
        if wv_terms:
            wv_sorted = sorted(wv_terms, key=len, reverse=True)
            worldview_re = re.compile("|".join(WORLDVIEW_TERM_REGEX_OVERRIDES.get(t, re.escape(t)) for t in wv_sorted))

    findings: list[Row] = []
    variant_hits: dict[tuple[str, str], dict[str, list[str]]] = {
        pair: {pair[0]: [], pair[1]: []} for pair in variant_pairs
    }

    def is_enabled(code: str, uid: str = "") -> bool:
        c = code.upper()
        if c in disabled:
            return False
        if uid and c in uid_rule_exemptions.get(uid, set()):
            return False
        return True

    def add_finding(fd: Row, entry: Row | None = None) -> None:
        uid = str(fd.get("uid") or "")
        if not is_enabled(fd["code"], uid):
            return
        if entry is not None:
            fd.setdefault("original", entry.get("original", ""))
            fd.setdefault("translation", entry.get("translation", ""))
        findings.append(fd)

    checked_entries = 0
    for entry in entries:
        zh = entry.get("translation") or ""
        if not zh.strip():
            continue
        checked_entries += 1
        uid = entry["uid"]
        orig_raw = entry.get("original") or ""
        orig_clean = qa_check.strip_marks_and_urls(orig_raw)
        zh_clean = qa_check.strip_marks_and_urls(zh)

        # 1. 角色声线与敬称（检查前剔除 <i>...</i> 斜体舞台旁白）
        voice = attribute_speaker(entry, orig_clean, voices)
        if voice is not None:
            orig_voice_clean = qa_check.strip_marks_and_urls(_strip_italic_stage_directions(orig_raw))
            zh_voice_clean = qa_check.strip_marks_and_urls(_strip_italic_stage_directions(zh))
            for vf in _check_voice(entry, orig_voice_clean, zh_voice_clean, voice):
                add_finding(vf, entry)

        # 2. 原译否定极性（仅限拉丁语系原文）
        if is_enabled("L_NEGATION_MISMATCH", uid):
            neg_fd = _check_negation(entry, orig_clean, zh_clean, neg_exempt_re)
            if neg_fd is not None:
                add_finding(neg_fd, entry)

        # 3. 翻译腔
        if is_enabled("L_TRANSLATIONESE", uid):
            tr_fd = _check_translationese(entry, zh_clean)
            if tr_fd is not None:
                add_finding(tr_fd, entry)

        # 4a. 常见简中错别字/非标准写法
        if is_enabled("L_TYPO_VARIANT", uid):
            for bad, good in typo_variants:
                if bad in zh_clean:
                    add_finding({
                        "code": "L_TYPO_VARIANT",
                        "severity": "high",
                        "uid": uid,
                        "file": entry["file"],
                        "key": entry["key"],
                        "detail": f"疑似错别字/非规范写法「{bad}」，建议改为「{good}」",
                    }, entry)

        # 4b. 高频虚词/助词相邻叠字错别字
        if is_enabled("L_FUNC_STUTTER", uid):
            for st_fd in _check_func_stutter(entry, zh_clean):
                add_finding(st_fd, entry)

        # 4c. 收集全库异体对统计
        for a, b in variant_pairs:
            if a in zh_clean:
                variant_hits[(a, b)][a].append(uid)
            if b in zh_clean:
                variant_hits[(a, b)][b].append(uid)

        # 6. 可选非中式世界观文化穿越词（默认关闭，仅 --worldview non-cn 开启）
        if worldview_re is not None and is_enabled("L_WORLDVIEW_ANACHRONISM", uid):
            wv_hits = list(dict.fromkeys(worldview_re.findall(zh_clean)))
            if wv_hits:
                add_finding({
                    "code": "L_WORLDVIEW_ANACHRONISM",
                    "severity": "low",
                    "uid": uid,
                    "file": entry["file"],
                    "key": entry["key"],
                    "detail": f"非中式世界观语境出现疑似中式文化穿越词：{'、'.join(f'「{h}」' for h in wv_hits[:5])}",
                }, entry)

        # 自定义规则
        for cp in custom_patterns:
            if not is_enabled(cp["code"], uid):
                continue
            if cp["file_re"] and not cp["file_re"].search(entry["file"]):
                continue
            if cp["key_re"] and not cp["key_re"].search(entry["key"]):
                continue
            target_text = orig_clean if cp["scope"] == "original" else zh_clean
            m = cp["pattern"].search(target_text)
            if m:
                add_finding({
                    "code": cp["code"],
                    "severity": cp["severity"],
                    "uid": uid,
                    "file": entry["file"],
                    "key": entry["key"],
                    "detail": f"{cp['message']}（命中：{m.group(0)}）",
                }, entry)

    # 4c 汇总：仅当同一对异体在全库同时出现时告警
    if is_enabled("L_VARIANT_DRIFT"):
        for (a, b), buckets in variant_hits.items():
            uids_a = buckets[a]
            uids_b = buckets[b]
            if uids_a and uids_b:
                add_finding({
                    "code": "L_VARIANT_DRIFT",
                    "severity": "medium",
                    "uid": "*",
                    "file": "",
                    "key": "",
                    "detail": (
                        f"全库同时出现异体写法「{a}」（{len(uids_a)} 条，如 {', '.join(uids_a[:3])}）与"
                        f"「{b}」（{len(uids_b)} 条，如 {', '.join(uids_b[:3])}），建议统一"
                    ),
                    "evidence": {
                        "pair": [a, b],
                        "counts": {a: len(uids_a), b: len(uids_b)},
                        "sample_uids": {a: uids_a[:5], b: uids_b[:5]},
                    },
                })

    # 5. 跨文件/跨分片未登记次级专名漂移
    if is_enabled("L_TERM_DRIFT"):
        for df in _detect_term_drift(entries, official_aliases, ignored_drift_entities, cjk_span_stopwords):
            add_finding(df)

    # 排序：高危在前，其次规则码、文件与 uid
    findings.sort(key=lambda f: (-SEVERITY_RANK.get(f["severity"], 0), f["code"], f.get("file", ""), f.get("uid", "")))

    by_severity = Counter(f["severity"] for f in findings)
    by_code = Counter(f["code"] for f in findings)
    return {
        "schema_version": 1,
        "summary": {
            "total_entries": len(entries),
            "checked_entries": checked_entries,
            "total_findings": len(findings),
            "by_severity": {
                "high": by_severity.get("high", 0),
                "medium": by_severity.get("medium", 0),
                "low": by_severity.get("low", 0),
            },
            "by_code": dict(sorted(by_code.items())),
        },
        "findings": findings,
    }


def evaluate_gate(report: dict[str, Any], fail_on: str) -> str:
    if fail_on == "none":
        return "PASS"
    threshold = SEVERITY_RANK[fail_on]
    for fd in report.get("findings") or []:
        if SEVERITY_RANK.get(fd.get("severity", "low"), 0) >= threshold:
            return "FAIL"
    return "PASS"


def _clip(text: str, limit: int = 120) -> str:
    flat = " ".join((text or "").splitlines()).strip()
    return flat if len(flat) <= limit else flat[:limit] + "…"


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    sev = summary["by_severity"]
    lines = [
        "# 风格与语料一致性 Lint 报告",
        "",
        f"- 门禁结论：**{summary.get('gate', 'PASS')}**（`fail_on={summary.get('fail_on', 'none')}`）",
        f"- 扫描词条：{summary['checked_entries']} / {summary['total_entries']} 条",
        f"- 命中总数：**{summary['total_findings']}** 条（High: {sev['high']} / Medium: {sev['medium']} / Low: {sev['low']}）",
        "",
    ]
    if summary["by_code"]:
        lines.extend(["## 规则分布", "", "| 规则码 | 命中数 |", "|---|---:|"])
        for code, count in summary["by_code"].items():
            lines.append(f"| `{code}` | {count} |")
        lines.append("")

    for level, heading in (("high", "High（高优先级）"), ("medium", "Medium（中优先级）"), ("low", "Low（参考建议）")):
        items = [f for f in report["findings"] if f["severity"] == level]
        lines.append(f"## {heading} · {len(items)} 条")
        lines.append("")
        if not items:
            lines.append("无。")
            lines.append("")
            continue
        for fd in items:
            loc = f"`{fd['file']}` · `{fd['key']}`" if fd.get("file") else "全库级"
            speaker_s = f" · 角色 `{fd['speaker']}`" if fd.get("speaker") else ""
            lines.append(f"- **`[{fd['code']}]`** uid=`{fd['uid']}` · {loc}{speaker_s}")
            lines.append(f"  - 说明：{fd['detail']}")
            if fd.get("original"):
                lines.append(f"  - 原文：`{_clip(fd['original'])}`")
            if fd.get("translation"):
                lines.append(f"  - 译文：`{_clip(fd['translation'])}`")
        lines.append("")
    return "\n".join(lines)


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="对翻译语料执行 100% 确定性风格与一致性 Lint 检查。")
    parser.add_argument("--packs-dir", type=Path, default=None, help="模式 A：build_web_packs.py 输出包目录")
    parser.add_argument("--trans-dir", type=Path, default=None, help="模式 A：译文输出目录（pack_*_out.json）")
    parser.add_argument("--allow-partial", action="store_true", help="模式 A 允许只检查已完成的译文包")
    parser.add_argument("--strings", nargs="+", default=None, help="模式 B：ParaTranz 词条 JSON、扁平列表、容器对象（results/items/strings/units/entries/terms）或 {uid: zh} 字典")
    parser.add_argument("--source-strings", nargs="+", default=None, help="模式 B 可选：当 --strings 为 {uid: zh} 字典时补充原文与元数据")
    parser.add_argument("--json-key", default=None, help="模式 B 可选：显式指定 JSON 顶层容器键名（如 units / entries / terms / custom）")
    parser.add_argument("--files", type=Path, default=None, help="模式 B 可选：ParaTranz files.json")
    parser.add_argument("--voices", type=Path, default=None, help="可选：角色声音卡 JSON（兼容 prescan_entities 模板并支持扩展规则字段）")
    parser.add_argument("--terms", nargs="*", default=[], help="可选：官方术语表 JSON（防次级专名漂移误报）")
    parser.add_argument("--rules", type=Path, default=None, help="可选：自定义规则与豁免 JSON")
    parser.add_argument("--worldview", choices=("default", "non-cn"), default="default", help="可选：世界观语境（默认 default；传 non-cn 开启非中式语境文化穿越词检查 L_WORLDVIEW_ANACHRONISM）")
    parser.add_argument("--disable", action="append", default=[], help="禁用的规则码（逗号分隔，可重复传参）")
    parser.add_argument("--fail-on", choices=("none", "high", "medium", "low"), default="none", help="达到该级别时返回非零退出码（默认 none，仅提示返回 0）")
    parser.add_argument("--report", type=Path, default=None, help="可选：JSON 报告输出路径")
    parser.add_argument("--render-md", type=Path, default=None, help="可选：Markdown 报告输出路径")
    args = parser.parse_args(argv)

    mode_a = args.packs_dir is not None or args.trans_dir is not None
    mode_b = args.strings is not None
    if mode_a and mode_b:
        parser.error("--packs-dir/--trans-dir 与 --strings 互斥，请二选一。")
    if not mode_a and not mode_b:
        parser.error("必须提供 --packs-dir + --trans-dir 或 --strings。")
    if mode_a and (args.packs_dir is None or args.trans_dir is None):
        parser.error("模式 A 必须同时提供 --packs-dir 和 --trans-dir。")

    try:
        if mode_a:
            entries = load_entries_from_packs(args.packs_dir, args.trans_dir, allow_partial=args.allow_partial)
        else:
            entries = load_entries_from_strings(
                args.strings,
                source_paths=args.source_strings,
                files_path=args.files,
                json_key=args.json_key,
            )
        voices = compile_lint_voices(args.voices)
        custom_rules = load_custom_rules(args.rules)
    except (OSError, ValueError, re.error) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    disabled = {
        code.strip().upper()
        for raw in args.disable
        for code in raw.split(",")
        if code.strip()
    }
    report = lint_corpus(
        entries,
        voices=voices,
        term_paths=args.terms,
        custom_rules=custom_rules,
        disabled_rules=disabled,
        worldview=args.worldview,
    )
    gate = evaluate_gate(report, args.fail_on)
    report["summary"]["fail_on"] = args.fail_on
    report["summary"]["gate"] = gate
    report["options"] = {
        "fail_on": args.fail_on,
        "worldview": args.worldview,
        "json_key": args.json_key,
        "disabled_rules": sorted(disabled),
        "voices_loaded": len(voices),
        "terms_files": len(args.terms),
        "rules_file": args.rules.name if args.rules else None,
    }

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.render_md:
        args.render_md.parent.mkdir(parents=True, exist_ok=True)
        args.render_md.write_text(render_markdown(report), encoding="utf-8")

    s = report["summary"]
    sev = s["by_severity"]
    print(
        f"Style Lint 结论：{gate}（fail_on={args.fail_on}）\n"
        f"  扫描词条：{s['checked_entries']}/{s['total_entries']} | 命中总数：{s['total_findings']}"
        f"（high={sev['high']}, medium={sev['medium']}, low={sev['low']}）"
    )
    if args.report:
        print(f"  JSON 报告：{args.report}")
    if args.render_md:
        print(f"  Markdown 报告：{args.render_md}")
    return 0 if gate == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
