#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读预扫 ParaTranz 快照：已校短词定译、未登记专名和角色对白样本。"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterator

if __package__:
    from . import build_web_packs as packs
else:
    import build_web_packs as packs


Row = dict[str, Any]
DEFAULT_TITLE_KEY = r"_(Title|AlternateTitle|Name)$"
CHARACTER_KEY = re.compile(r"_(Character|NPC|Companion)_Title$", re.IGNORECASE)
SLASH_RE = re.compile(r"(?<![\w:/])/(?P<slash>[^/\r\n]{1,80})/(?![\w/])")
CAPITAL = r"[A-ZÀ-ÖØ-Þ][^\W_]*(?:['’-][^\W_]+)*"
JOIN = r"[ \t]+(?:(?:of the|of|the|de|del|da|van|von|&)[ \t]+)?"
ENTITY_RE = re.compile(SLASH_RE.pattern + rf"|(?<![\w-]){CAPITAL}(?:{JOIN}{CAPITAL}){{0,7}}(?![\w-])")
WORD_RE = re.compile(r"(?<![\w-])[A-Za-zÀ-ÖØ-öø-ÿ][^\W_]*(?:['’-][^\W_]+)*(?![\w-])")
SENTENCE_BREAKS = frozenset("\r\n.!?…:：。！？\"'“”‘’「」『』«»")
# 不把常见句首词和人称代词拼到后面的专名上。已知完整名称和显式 /专词/ 优先。
LEAD_WORDS = set("""a an the i i'm i've i'll i'd we you he she it they this that these those my your
his her its our their as at by for from in into of on to with and but or so if when while then now
how what where who why do does did is are was were can could would should will no yes not there here
go see meet visit find ask help tell talk return take get look leave enter""".split())
QUOTE_RE = re.compile(
    r'“([^”\n]+)”|「([^」\n]+)」|『([^』\n]+)』|"([^"\n]+)"|‘([^\n]+?)’(?![A-Za-z])'
    r"|(?<![A-Za-z])'([^\n]+?)'(?![A-Za-z])"
)
SPEECH_VERB = r"(?:say[s]?|said|ask[s]?|asked|repl(?:y|ies|ied)|answer(?:s|ed)?|whisper(?:s|ed)?|shout(?:s|ed)?|add(?:s|ed)?|exclaim(?:s|ed)?|mutter(?:s|ed)?)"


def identity(text: str) -> str:
    return " ".join(text.split()).replace("’", "'").casefold()


def short_name(text: str) -> str:
    """仅保留有文字的短名称；去掉成对斜杠，便于与正文和 PZ 别名对照。"""
    text = text.strip()
    wrapped = SLASH_RE.fullmatch(text)
    if wrapped:
        text = wrapped['slash'].strip()
    if (len(text) > 80 or len(text.split()) > 8 or not any(c.isalpha() for c in text)
            or re.search(r"[\r\n!?。！？;；]|\.$", text) or packs.MARK_RE.search(text)):
        return ""
    return " ".join(text.split())


def stage(row: Row) -> int:
    try:
        return int(row.get("stage") or 0)
    except (TypeError, ValueError):
        return 0


def build_confirmed_lexicon(confirmed: list[Row], title_re: re.Pattern[str]) -> tuple[dict[str, str], dict[str, str], int]:
    names: dict[str, str] = {}
    characters: dict[str, str] = {}
    translations: dict[str, set[str]] = defaultdict(set)
    for row in confirmed:
        key = str(row.get("key") or "")
        character = CHARACTER_KEY.search(key)
        titled = title_re.search(key) or str(row.get("context") or "").strip()
        if not (character or titled):
            continue
        en = short_name(str(row.get("original") or ""))
        if not en:
            continue
        token = identity(en)
        if character:
            characters.setdefault(token, en)
        zh = str(row.get("translation") or "").strip()
        if not short_name(zh):
            continue
        if titled:
            names.setdefault(token, en)
        parsed = packs.parse_translation_options(zh)
        # /名称/ 有两种匹配形式，但只有一个译法；多选译法不能自动锁定。
        if parsed["slash_wrapped"]:
            parsed = packs.parse_translation_options(zh[1:-1])
        if len(parsed["options"]) > 1:
            translations[token].update(parsed["options"])
        else:
            translations[token].add(zh)

    unique = {k: next(iter(values)) for k, values in translations.items() if len(values) == 1}
    lexicon = {en: unique[k] for k, en in names.items() if k in unique}
    roles = {name: unique.get(k, "") for k, name in characters.items()}
    return lexicon, roles, len(names) - len(lexicon)


def official_aliases(raw_paths: list[str]) -> set[str]:
    """登记即排除，包含缺译术语和不同分页中的补充别名。"""
    aliases: set[str] = set()
    if not raw_paths:
        return aliases
    for path in packs.expand_input_paths(raw_paths, skip_meta_in_dir=False):
        for row in packs.unwrap_items(packs.load_json(path)):
            aliases.update(identity(a) for a in packs.normalize_term_aliases(row, min_length=1))
            if row.get("aliases"):
                extra = packs.normalize_term_aliases({"variants": row["aliases"]})
                aliases.update(identity(a) for a in extra)
    return aliases


def entities(text: str, known: set[str]) -> Iterator[str]:
    # 单次匹配：斜杠内的词组不会再被大写规则重复计数，标签也不会污染词频。
    for match in ENTITY_RE.finditer(text):
        if match["slash"] is not None:
            name = short_name(match["slash"])
            if name:
                yield name
            continue
        phrase = re.sub(r"['’]s$", "", match[0])
        words = phrase.split()
        while words and identity(phrase) not in known and identity(words[0]) in LEAD_WORDS:
            words.pop(0)
            phrase = " ".join(words)
        if not words or not phrase[0].isupper():
            continue
        if len(words) > 1 and len(set(words)) == 1 and identity(phrase) not in known:
            yield from words
        elif len(phrase) > 1 or identity(phrase) in known:
            yield phrase


def scan_terms(targets: list[tuple[int, Row]], lexicon: dict[str, str], official: set[str], min_freq: int) -> Row:
    confirmed = {identity(en): (en, zh) for en, zh in lexicon.items()}
    known = official.union(confirmed)
    counts: Counter[str] = Counter()
    lowercase: Counter[str] = Counter()
    mid_caps: Counter[str] = Counter()
    slash_terms: set[str] = set()
    spellings: dict[str, str] = {}
    sample_ids: dict[str, list[Any]] = defaultdict(list)
    for index, row in targets:
        uid = row.get("id")
        if uid is None:
            uid = f"row_{index:05d}"
        text = packs.MARK_RE.sub("\n", str(row["original"]))
        # 按整个目标语料统计单词，不受候选短语分组和最低频次影响。
        for match in WORD_RE.finditer(text):
            word = re.sub(r"['’]s$", "", match[0])
            if word.islower():
                lowercase[identity(word)] += 1
            elif word[0].isupper():
                pos = match.start() - 1
                while pos >= 0 and text[pos] in " \t\u00a0":
                    pos -= 1
                if pos >= 0 and text[pos] not in SENTENCE_BREAKS:
                    mid_caps[identity(word)] += 1
        slash_terms.update(identity(m["slash"]) for m in SLASH_RE.finditer(text))
        for name in entities(text, known):
            token = identity(name)
            if token in official:
                continue
            counts[token] += 1
            spellings.setdefault(token, name)
            ids = sample_ids[token]
            if len(ids) < 5 and uid not in ids:
                ids.append(uid)

    matched, unknown = [], []
    for token in sorted(counts, key=lambda k: (-counts[k], k)):
        if counts[token] < min_freq:
            break
        info = {"count": counts[token], "sample_ids": sample_ids[token]}
        if token in confirmed:
            en, zh = confirmed[token]
            matched.append({"en": en, "zh": zh, **info})
        elif " " in token or token in slash_terms or mid_caps[token] > lowercase[token]:
            unknown.append({"en": spellings[token], **info})
    return {"matched_from_confirmed": matched, "unregistered_candidates": unknown}


def dialogue(row: Row, speaker_re: re.Pattern[str]) -> Iterator[tuple[str, str, str]]:
    """按原文的发言标记定位说话人；多段对白只在译文引号一一对应时配对。"""
    en = re.sub(r"\[[^\]\n]*\]", "", str(row.get("original") or "")).strip()
    zh = str(row.get("translation") or "").strip()
    key = str(row.get("key") or "")
    if not en or not zh or CHARACTER_KEY.search(key):
        return
    metadata = key.replace("_", " ") + "\n" + str(row.get("context") or "")
    speakers = {identity(m[0]) for m in speaker_re.finditer(metadata)}
    if not speakers and not speaker_re.search(en):
        return
    original = list(QUOTE_RE.finditer(en))
    translated = list(QUOTE_RE.finditer(zh))
    if len(original) != len(translated):
        return
    if not original:
        # 无引号时只认剥掉标签后的行首发言标记，不从任务键或上下文推测说话人。
        name = speaker_re.match(en)
        if not name or en[name.end():name.end() + 1] not in (":", "："):
            return
        source = en[name.end() + 1:].strip()
        quote = re.split(r"[:：]", zh, maxsplit=1)[-1].strip()
        if source and len(quote) <= 300 and any(c.isalpha() for c in quote):
            yield identity(name[0]), source, quote
        return

    for i, utterance in enumerate(original):
        start = original[i - 1].end() if i else 0
        end = original[i + 1].start() if i + 1 < len(original) else len(en)
        before = en[start:utterance.start()].rstrip()[-100:]
        after = en[utterance.end():end].lstrip()[:100]
        # 优先采用紧邻引号的 Name: / Name says / said Name，避免把称呼当成说话者。
        leading = list(speaker_re.finditer(before))
        speaker = ""
        if leading:
            last = leading[-1]
            tail = before[last.end():].strip()
            if re.fullmatch(rf"[:：—-]|{SPEECH_VERB}\s*[,.:：]?", tail, re.I):
                speaker = identity(last[0])
        following = speaker_re.search(after)
        if not speaker and following:
            prefix = after[:following.start()].strip(" ,.-—")
            suffix = after[following.end():].lstrip()
            if re.fullmatch(SPEECH_VERB, prefix, re.I) or (not prefix and re.match(SPEECH_VERB + r"\b", suffix, re.I)):
                speaker = identity(following[0])
        if not speaker and len(speakers) == 1:
            speaker = next(iter(speakers))
        if not speaker:
            # 没有显式标签时，仅接受引号外同一小段中唯一的角色名。
            nearby = {identity(m[0]) for m in speaker_re.finditer(before + "\n" + after)}
            if len(nearby) == 1:
                speaker = next(iter(nearby))
        if not speaker:
            continue
        source = utterance[0][1:-1].strip()
        quote = translated[i][0][1:-1].strip()
        if len(quote) <= 300 and any(c.isalpha() for c in quote):
            yield speaker, source, quote


def sample_voices(confirmed: list[Row], roles: dict[str, str], file_map: dict[int, str], max_quotes: int) -> tuple[list[Row], str]:
    samples: dict[str, dict[str, tuple[str, Row]]] = defaultdict(dict)
    if roles and max_quotes:
        names = "|".join(re.escape(n) for n in sorted(roles, key=len, reverse=True))
        speaker_re = re.compile(r"(?<!\w)(?:" + names + r")(?!\w)")
        for row in confirmed:
            for token, source, quote in dialogue(row, speaker_re):
                quotes = samples[token]
                if len(quotes) < max_quotes:
                    quotes.setdefault(quote, (source, row))
    lines = ["# 已校角色对白样本", "", "按发言标记、键名、上下文或引号附近的角色名检索。请对照来源核实说话人，再填写 voice。"]
    cards = []
    for name, zh in roles.items():
        quotes = samples[identity(name)]
        cards.append({"name": name, "zh": zh, "aliases": [name], "voice": "", "examples": list(quotes)})
        lines.extend(["", f"## {name} · {zh}（{len(quotes)}）"])
        for quote, (source, row) in quotes.items():
            filename = packs.resolve_file_name(row, file_map)
            lines.extend(["", f"- `{row.get('id', '')}` · `{filename}` · `{row.get('key', '')}`",
                          f"  - 原文：{source}", f"  - 译文：{quote}"])
    return cards, "\n".join(lines) + "\n"


def render_report(stats: dict[str, int], terms: Row) -> str:
    lines = ["# 专名预扫", "", *(f"- {key}：{value}" for key, value in stats.items()), "",
             "按原文出现次数统计，样例 ID 仅列前五条。已排除官方术语及别名；有多种译法的词不自动锁定。"]
    for bucket, entries in terms.items():
        lines.extend(["", f"## {bucket}（{len(entries)}）", "", "| 原文 | 已校定译 | 次数 | 样例 ID |", "|---|---|---:|---|"])
        for item in entries:
            en = item["en"].replace("|", r"\|")
            zh = item.get("zh", "").replace("|", r"\|")
            ids = ", ".join(map(str, item["sample_ids"]))
            lines.append(f"| {en} | {zh} | {item['count']} | {ids} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="从本地 ParaTranz 快照预扫定译、未登记专名和角色对白。")
    parser.add_argument("--strings", required=True, nargs="+", action="extend", help="词条 JSON，可传多文件、通配符或目录")
    parser.add_argument("--files", type=Path, help="可选：files.json，用于标注样本来源")
    parser.add_argument("--terms", nargs="*", action="extend", default=[], help="官方术语分页 JSON 或通配符")
    parser.add_argument("--min-confirmed-stage", type=int, default=5, help="已校 stage 下限（默认 5）")
    parser.add_argument("--target-stages", default="0,1", help="要预扫的 stage，逗号分隔（默认 0,1）")
    parser.add_argument("--title-key-regex", default=DEFAULT_TITLE_KEY, help="定译标题键正则；另收录非空 context 的短词条")
    parser.add_argument("--min-freq", type=int, default=2, help="候选专名的最低出现次数（默认 2）")
    parser.add_argument("--characters", nargs="+", action="extend", help="手动指定角色原名，空格或逗号分隔；缺省从已校角色标题识别")
    parser.add_argument("--max-quotes", type=int, default=6, help="每人最多抽取的不同台词数（默认 6）")
    parser.add_argument("--out-dir", required=True, type=Path, help="五个预扫文件的输出目录")
    args = parser.parse_args()
    try:
        target_stages = {int(s) for s in args.target_stages.split(",") if s.strip()}
        title_re = re.compile(args.title_key_regex, re.IGNORECASE)
    except (ValueError, re.error) as exc:
        parser.error(str(exc))
    if not target_stages or args.min_freq < 1 or args.max_quotes < 0:
        parser.error("--target-stages 不能为空，--min-freq 须为正数，--max-quotes 不能为负。")

    rows = packs.load_strings_multi(packs.expand_input_paths(args.strings))
    file_map = packs.build_file_map(args.files)
    official = official_aliases(args.terms)
    confirmed, targets = [], []
    for index, row in enumerate(rows, 1):
        level = stage(row)
        if level >= args.min_confirmed_stage:
            confirmed.append(row)
        if level in target_stages and str(row.get("original") or "").strip():
            targets.append((index, row))
    lexicon, roles, conflicts = build_confirmed_lexicon(confirmed, title_re)
    terms = scan_terms(targets, lexicon, official, args.min_freq)
    if args.characters:
        manual = {identity(n): n.strip() for raw in args.characters for n in raw.split(",") if n.strip()}
        translations = {identity(n): zh for n, zh in {**lexicon, **roles}.items()}
        roles = {name: translations.get(k, "") for k, name in manual.items()}
    cards, voice_md = sample_voices(confirmed, roles, file_map, args.max_quotes)
    stats = {
        "confirmed_rows": len(confirmed), "target_rows": len(targets),
        "confirmed_lexicon": len(lexicon), "ambiguous_excluded": conflicts,
        "matched_from_confirmed": len(terms["matched_from_confirmed"]),
        "unregistered_candidates": len(terms["unregistered_candidates"]),
        "characters": len(cards), "sampled_characters": sum(bool(c["examples"]) for c in cards),
        "voice_samples": sum(len(c["examples"]) for c in cards),
    }
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    for filename, data in (("confirmed_lexicon.json", lexicon), ("provisional_terms.json", terms),
                           ("character_voices.template.json", cards)):
        (out / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "prescan_report.md").write_text(render_report(stats, terms), encoding="utf-8")
    (out / "voice_samples.md").write_text(voice_md, encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
