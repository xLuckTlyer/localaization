#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按切包顺序执行翻译或审校请求与 QA 返修，仅翻译时滚动锁表；默认仅在本地预览。"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

if __package__:
    from . import build_web_packs as packs, qa_check
else:
    import build_web_packs as packs
    import qa_check


PROVIDERS = {
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini", "OPENAI_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-2.5-flash", "GEMINI_API_KEY"),
}
Row = dict[str, Any]
Transport = Callable[[urllib.request.Request], Row]


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse 默认会回显未知参数及其值，可能包含误传的明文密钥。
        super().error("参数无效，请查看 --help；密钥仅从环境变量读取，--execute 与 --dry-run 互斥。")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--packs-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--provider", choices=PROVIDERS, default="openai")
    parser.add_argument("--base-url", help="API 根地址（含版本路径，不含密钥或查询参数）")
    parser.add_argument("--model")
    parser.add_argument("--api-key-env", help="仅指定环境变量名；不指定时依次读取供应商变量和 MT_API_KEY")
    parser.add_argument("--terms", action="extend", nargs="+", default=[], help="补充官方术语表（可传多个分页或通配符）")
    parser.add_argument("--strict-newline", action="store_true")
    parser.add_argument("--ignore-bracket-labels", action="store_true", help="对无对应闭合 [/...]、不含 '=' 且未命中保护正则的可译方括号文本标签放行（透传至翻译与二审 QA）")
    parser.add_argument("--protect-bracket-regex", default=None, help="覆盖默认的方括号变量保护正则（默认保护 [q:...]/[var:...] 等冒号命名空间短前缀变量；传空串可关闭）")
    parser.add_argument("--allow-extra-paired-tags", default="", help="允许译文/二审建议相对原文新增严格成对且未破坏嵌套的标签名（逗号分隔，如 b,i）")
    parser.add_argument("--context-byte-limit", choices=("off", "auto", "utf8", "utf16le"), default="off", help="解析 context 字节上限并按指定编码校验（默认 off；透传至翻译与二审 QA）")
    parser.add_argument("--max-retries", type=int, default=2, help="每包 QA 失败后最多返修次数，默认 2")
    parser.add_argument("--http-retries", type=int, default=3, help="每次请求最多重试次数，默认 3，0 禁用")
    parser.add_argument("--retry-base-delay", type=float, default=5.0, help="指数退避初始秒数，默认 5")
    parser.add_argument("--retry-max-delay", type=float, default=30.0, help="单次等待上限（秒），默认 30")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="仅打印计划，不写文件、不联网（默认）")
    mode.add_argument("--execute", action="store_true", help="实际向指定服务发送请求并写出结果")
    args = parser.parse_args(argv)
    if args.max_retries < 0 or args.http_retries < 0:
        parser.error("重试次数必须非负")
    if any(not math.isfinite(d) or d < 0 for d in (args.retry_base_delay, args.retry_max_delay)):
        parser.error("等待秒数必须非负且有限")
    if args.api_key_env is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", args.api_key_env):
        parser.error("--api-key-env")
    if args.protect_bracket_regex is None:
        args.protect_bracket_re = qa_check.DEFAULT_PROTECT_BRACKET_RE
    elif args.protect_bracket_regex == "":
        args.protect_bracket_re = None
    else:
        try:
            args.protect_bracket_re = re.compile(args.protect_bracket_regex)
        except re.error:
            parser.error("--protect-bracket-regex")
    args.allowed_paired_tags = qa_check.parse_tag_list(args.allow_extra_paired_tags)
    base, model, _ = PROVIDERS[args.provider]
    args.base_url = (args.base_url or base).rstrip("/")
    args.model = args.model or model
    return args


def _qa_constraint_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "ignore_bracket_labels": bool(getattr(args, "ignore_bracket_labels", False)),
        "protect_bracket_re": getattr(args, "protect_bracket_re", qa_check.DEFAULT_PROTECT_BRACKET_RE),
        "allow_extra_paired_tags": getattr(args, "allowed_paired_tags", frozenset()),
        "context_byte_limit": getattr(args, "context_byte_limit", "off"),
    }


def build_request(args: argparse.Namespace, system: str, user: str, key: str) -> urllib.request.Request:
    headers = {"Content-Type": "application/json"}
    if args.provider == "openai":
        url = args.base_url + "/chat/completions"
        payload = {"model": args.model, "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": user},
        ]}
        if key:
            headers["Authorization"] = "Bearer " + key
    else:
        model = args.model.removeprefix("models/")
        url = f"{args.base_url}/models/{quote(model, safe='')}:generateContent"
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
        }
        if key:
            headers["x-goog-api-key"] = key
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return urllib.request.Request(url, data=data, headers=headers, method="POST")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # 不向重定向目标转发认证头或项目内容。
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_transport(request: urllib.request.Request) -> Row:
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=180) as response:
        return json.load(response)


def _request_with_retries(args: argparse.Namespace, request: urllib.request.Request, transport: Transport,
                          record: Row, sleep_fn: Callable[[float], None]) -> Row:
    delay = args.retry_base_delay
    for attempt in range(args.http_retries + 1):
        wait = delay
        try:
            return transport(request)
        except urllib.error.HTTPError as exc:  # HTTPError 也是 URLError，必须先按状态码筛选。
            exc.close()
            if exc.code not in (429, 500, 502, 503, 504) or attempt == args.http_retries:
                raise
            retry_after = (exc.headers or {}).get("Retry-After", "").strip()
            if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", retry_after):
                wait = float(retry_after)
        except (TimeoutError, ConnectionResetError, urllib.error.URLError):
            if attempt == args.http_retries:
                raise
        sleep_fn(min(wait, args.retry_max_delay))
        record["http_retries"] += 1
        delay = min(delay * 2, args.retry_max_delay)


def unpack_response(provider: str, data: Row, record: Row) -> str:
    """先累计本次账单；即使模型输出不可用，已消耗的 Token 也要保留。"""
    if provider == "openai":
        usage = data.get("usage") or {}
        details = usage.get("prompt_tokens_details") or {}
        cached = details.get("cached_tokens", usage.get("prompt_cache_hit_tokens", usage.get("cached_tokens")))
        record["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        record["cached_tokens"] += int(cached or 0)
        record["completion_tokens"] += int(usage.get("completion_tokens") or 0)
        text = data["choices"][0]["message"]["content"]
    else:
        usage = data.get("usageMetadata") or {}
        record["prompt_tokens"] += int(usage.get("promptTokenCount") or 0)
        record["cached_tokens"] += int(usage.get("cachedContentTokenCount") or 0)
        record["completion_tokens"] += int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not isinstance(text, str):
        raise ValueError("缺少文本响应")
    return text


def term_key(en: str) -> str:
    return en.strip().strip("/").strip().casefold()


def _pack_mode(pack: Row) -> str:
    return pack.get("mode") or pack.get("meta", {}).get("mode") or "translate"


def load_inputs(args: argparse.Namespace) -> tuple[list[Path], dict[str, Row]]:
    index_path = args.packs_dir / "index.json"
    index = packs.load_json(index_path) if index_path.exists() else {}
    files = qa_check.pack_paths(args.packs_dir, index)

    official: dict[str, Row] = {}

    def protect(terms: list[Row]) -> None:
        for term in terms:
            for alias in (term["term"], *term.get("aliases", [])):
                official.setdefault(term_key(alias), term)

    protect(packs.compile_terms(args.terms))
    if "official_terms" in index:
        protect(index["official_terms"])
    else:
        # 旧包没有完整术语表。先收齐所有包的切片，避免后续包中的官方词被提前锁定。
        for path in files:
            pack = packs.load_json(path)
            if _pack_mode(pack) != "audit":
                protect(pack.get("matched_terms", []))
    return files, official


def first_uid(pack: Row, name: str) -> str:
    pattern = re.compile(r"(?<![a-z0-9_])" + re.escape(name) + r"(?![a-z0-9_])", re.IGNORECASE)
    return next((str(it["uid"]) for it in pack["items"] if pattern.search(it["original"])), "")


def build_messages(pack: Row, locked: dict[str, Row]) -> tuple[str, str, int]:
    full = pack["prompt_full"]
    body = pack.get("prompt_gem_body") or full
    if not body or not full.endswith(body):
        raise ValueError("切包提示词与动态正文不一致")
    system = full[:-len(body)]
    hits = []
    if locked and _pack_mode(pack) != "audit":
        originals = "\n".join(it["original"] for it in pack["items"]).casefold()
        for name, row in locked.items():
            if name in originals and first_uid(pack, name):
                hits.append({k: row.get(k, "") for k in ("en", "zh", "type", "note")})
    if hits:
        body += "\n\n### 本轮已锁定新增专名与角色口癖\n请沿用以下锁定译法：\n" + json.dumps(hits, ensure_ascii=False)
    return system, body, len(hits)


def register_discoveries(pack: Row, proposed: list, registry: Row, official: dict[str, Row],
                         locked: dict[str, Row], occurrences: dict[str, Row]) -> None:
    pack_id = pack["pack_id"]
    for item in proposed:
        if not isinstance(item, dict):
            continue
        en, zh = item.get("en"), item.get("zh")
        kind = item.get("type", "proper_noun")
        if not isinstance(en, str) or not isinstance(zh, str) or kind not in ("proper_noun", "character_quirk"):
            continue
        name, en, zh = term_key(en), en.strip(), zh.strip()
        if not name or not zh:
            continue
        uid = first_uid(pack, name)
        note = item.get("note") if isinstance(item.get("note"), str) else ""
        term = official.get(name)
        if term:
            canonical = term["term"]
            target = term["translation"]
            allowed = [target, *packs.parse_translation_options(target)["options"]]
            table, bucket = occurrences, "official_occurrences"
        else:
            existing = locked.get(name)
            canonical = existing["en"] if existing else en
            target = existing["zh"] if existing else zh
            allowed = [target]
            table, bucket = locked, "entries"
        if zh not in allowed:
            registry["conflicts"].append({
                "pack_id": pack_id, "uid": uid, "en": en, "locked_zh": target, "proposed_zh": zh,
                "source": "official" if term else "registry", "note": note,
            })
            continue
        key = term_key(canonical)
        if key not in table:
            row = {"en": canonical, "zh": target, "type": kind, "note": note.strip(),
                   "first_pack": pack_id, "first_uid": uid, "count": 0, "sources": []}
            registry[bucket].append(row)
            table[key] = row
        row = table[key]
        row["count"] += 1
        if pack_id not in row["sources"]:
            row["sources"].append(pack_id)


def save_json(path: Path, value: Any) -> None:
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def export_review(out: Path, locked: dict[str, Row], conflicts: list[Row]) -> None:
    def line(*cells: Any) -> str:
        return "| " + " | ".join(" ".join(str(c).splitlines()).replace("|", r"\|") for c in cells) + " |"

    lines = ["# 新增专名与角色口癖（待人工审核）", "",
             line("原文", "锁定译名", "类型", "备注", "首次包", "首次 UID", "次数", "来源包"),
             "|---|---|---|---|---|---|---|---|"]
    terms = []
    for row in locked.values():
        lines.append(line(row["en"], row["zh"], row["type"], row["note"], row["first_pack"], row["first_uid"],
                          row["count"], ", ".join(row["sources"])))
        terms.append({"term": row["en"], "translation": row["zh"], "note": row["note"]})
    lines.extend(["", "## 译名冲突（未覆盖）", "",
                  line("批次", "UID", "原文", "锁定译名", "建议译名", "锁定来源", "备注"), "|---|---|---|---|---|---|---|"])
    for c in conflicts:
        lines.append(line(c["pack_id"], c["uid"], c["en"], c["locked_zh"], c["proposed_zh"], c["source"], c["note"]))
    (out / "discovered_review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    save_json(out / "discovered_pz_terms.json", terms)


def execute_pack(args: argparse.Namespace, pack: Row, system: str, user: str, key: str,
                 transport: Transport, record: Row, sleep_fn: Callable[[float], None] = time.sleep) -> list:
    record["status"] = "failed"
    record.pop("errors", None)
    record.pop("error", None)
    for field in ("retries", "http_retries", "prompt_tokens", "cached_tokens", "completion_tokens"):
        record.setdefault(field, 0)
    audit = _pack_mode(pack) == "audit"
    prompt = user
    for attempt in range(args.max_retries + 1):
        if attempt:
            record["retries"] += 1
        request = build_request(args, system, prompt, key)
        try:
            response = _request_with_retries(args, request, transport, record, sleep_fn)
        except urllib.error.HTTPError as exc:
            record["error"] = f"HTTP {exc.code}"
            return []
        except Exception:
            # 外部 transport 的异常可能包含认证头、URL 或响应全文，不能回显。
            record["error"] = "transport_error"
            return []
        try:
            raw = unpack_response(args.provider, response, record)
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            record["error"] = "invalid_provider_response"
            return []
        qa_kwargs = _qa_constraint_kwargs(args)
        if audit:
            proposed = []
            try:
                result = qa_check.parse_audit_response(raw)
            except ValueError as exc:
                errors = [{"uid": "*", "code": "E_AUDIT_SCHEMA", "detail": str(exc)}]
            else:
                errors = qa_check.validate_audit_pack(pack, result, check_suggestions=True, **qa_kwargs)
            if not errors:
                save_json(args.out_dir / f"{pack['pack_id']}_audit.json", {
                    "pack_id": pack["pack_id"],
                    "checked_count": result["checked_count"],
                    "findings": qa_check.sanitize_audit_findings(result["findings"]),
                })
        else:
            try:
                translations, proposed = qa_check.parse_response(raw)
            except ValueError as exc:
                translations, proposed = {}, []
                errors = [{"uid": "*", "code": "E_PARSE", "detail": str(exc)}]
            else:
                errors = qa_check.check_pack(pack, translations, strict_newline=args.strict_newline, **qa_kwargs)["errors"]
            if not errors or attempt == args.max_retries:
                payload = {"translations": translations, "discovered_terms": proposed} if proposed else translations
                save_json(args.out_dir / f"{pack['pack_id']}_out.json", payload)
        if not errors or attempt == args.max_retries:
            record["status"] = "rework_needed" if errors else "passed"
            if errors:
                if key:
                    for err in errors:
                        for field in ("uid", "detail"):
                            err[field] = err[field].replace(key, "[REDACTED]")
                record["errors"] = errors
            return proposed
        prompt = (user + "\n\n### 上次回复\n" + raw + "\n\n### QA 返修\n请逐项修正以下硬错误，按原协议重新输出完整 JSON：\n"
                  + json.dumps(errors, ensure_ascii=False))


def run(args: argparse.Namespace, transport: Transport, sleep_fn: Callable[[float], None] = time.sleep) -> int:
    url = urlsplit(args.base_url)
    if url.scheme not in ("https", "http") or not url.hostname or url.username is not None or url.query or url.fragment:
        print("错误：--base-url 应为不含凭据、查询参数或片段的 HTTP(S) API 根地址。", file=sys.stderr)
        return 1
    env = args.api_key_env or PROVIDERS[args.provider][2]
    key = os.environ.get(env) or ("" if args.api_key_env else os.environ.get("MT_API_KEY", ""))
    config = f"{'execute' if args.execute else 'dry-run'} provider={args.provider} base_url={args.base_url} model={args.model}"
    print(config.replace(key, "[REDACTED]") if key else config)
    files, official = load_inputs(args)
    if not files:
        print("错误：未找到切包文件。", file=sys.stderr)
        return 1
    manifest_path = args.out_dir / "run_manifest.json"
    registry_path = args.out_dir / "discovered_registry.json"
    manifest = packs.load_json(manifest_path) if manifest_path.exists() else {"packs": {}}
    registry = None
    locked: dict[str, Row] = {}
    audit_files: list[Path] = []
    failed = False
    pending_packs = 0
    skipped_packs = 0
    total_est_system = 0
    total_est_user = 0
    total_est_output = 0
    for path in files:
        pack = packs.load_json(path)
        pid = pack.setdefault("pack_id", path.stem)
        if pid != path.stem or not pack["items"]:
            raise ValueError("切包 ID 或内容不合法")
        mode = _pack_mode(pack)
        audit = mode == "audit"
        if audit:
            audit_files.append(path)
        elif registry is None:
            registry = packs.load_json(registry_path) if registry_path.exists() else {"entries": [], "conflicts": []}
            locked = {term_key(row["en"]): row for row in registry["entries"] if term_key(row["en"]) not in official}
            occurrences = {term_key(row["en"]): row for row in registry.setdefault("official_occurrences", [])}
        record = manifest["packs"].setdefault(pid, {})
        prev_mode = record.get("mode")
        # 旧清单无 mode（可能是 translate 或 review），仅与 audit 冲突；已记录 mode 时切换任务须重置。
        if (prev_mode is None and audit) or (prev_mode is not None and prev_mode != mode):
            record = manifest["packs"][pid] = {"mode": mode}
        else:
            record.setdefault("mode", mode)
        skip = record.get("status") == "passed"
        system, user, hits = build_messages(pack, locked)
        meta = pack.get("meta", {})
        est_out = meta.get("est_output_tokens")
        if est_out is None:
            if audit:
                # 仅返回问题项：与切包一致，按约 10% 条目有问题、每项约 90 token 粗估。
                est_out = 16 + round(len(pack["items"]) * 0.1 * 90)
            else:
                est_out = round(sum(packs.word_count(i["original"]) for i in pack["items"]) * 1.7 + len(pack["items"]) * 12)
        est_sys = packs.estimate_tokens(system)
        est_usr = packs.estimate_tokens(user)
        if skip:
            skipped_packs += 1
        else:
            pending_packs += 1
            total_est_system += est_sys
            total_est_user += est_usr
            total_est_output += est_out
        print(f"{pid} {'skip (passed)' if skip else 'pending'} mode={mode} items={len(pack['items'])} "
              f"terms={len(pack.get('matched_terms', []))} voices={meta.get('voice_count', 0)} registry={hits} "
              f"estimated tokens: system={est_sys} user={est_usr} output={est_out}")
        if skip:
            continue
        if not args.execute:
            build_request(args, system, user, "")
            continue
        if not key.strip():
            print("错误：未设置指定的 API 密钥环境变量。", file=sys.stderr)
            return 1
        args.out_dir.mkdir(parents=True, exist_ok=True)
        proposed = execute_pack(args, pack, system, user, key, transport, record, sleep_fn)
        if record["status"] != "passed":
            failed = True
        elif not audit:
            register_discoveries(pack, proposed, registry, official, locked, occurrences)
            save_json(registry_path, registry)
        save_json(manifest_path, manifest)
        print(f"{pid} {record['status']} retries={record['retries']} http_retries={record['http_retries']} "
              f"{record.get('error', '')}".rstrip())
    if not args.execute:
        print(
            f"dry-run total pending={pending_packs} skipped={skipped_packs} "
            f"estimated tokens: system={total_est_system} user={total_est_user} "
            f"input={total_est_system + total_est_user} output={total_est_output}"
        )
    if args.execute and registry is not None:
        if not registry_path.exists():
            save_json(registry_path, registry)
        export_review(args.out_dir, locked, registry["conflicts"])
    if args.execute and audit_files:
        summary = qa_check.aggregate_audit(audit_files, args.out_dir, manifest["packs"], **_qa_constraint_kwargs(args))
        print(qa_check.audit_status(summary))
        if summary["errors"]:
            failed = True
    return int(failed)


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None, transport: Transport | None = None,
         sleep_fn: Callable[[float], None] = time.sleep) -> int:
    _ensure_utf8_stdio()
    args = parse_args(argv)
    try:
        return run(args, http_transport if transport is None else transport, sleep_fn)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"错误：请检查 API 地址、切包、术语表和输出目录中的 JSON（{type(exc).__name__}）。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
