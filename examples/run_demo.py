"""用虚构交稿和预设裁决回放一次离线审校；与首页及 CI 共用同一条命令。"""

import json
from pathlib import Path
import shutil
import subprocess
import sys


EXAMPLES = Path(__file__).resolve().parent
ROOT = EXAMPLES.parent
WORK = ROOT / "work_demo"


def run(tool, *args):
    subprocess.run([sys.executable, "-B", ROOT / "tools" / "mt" / tool, *args], check=True, cwd=ROOT)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    source = ("--strings", EXAMPLES / "sample_strings.json", "--terms", EXAMPLES / "sample_terms.json")
    guide = EXAMPLES / "sample_style_guide.md"
    packs, v1, v2 = WORK / "packs", EXAMPLES / "draft", WORK / "v2"
    audit = WORK / "audit"
    audit.mkdir(parents=True, exist_ok=True)
    run("inspect_pz_snapshot.py", *source)
    run("extract_style_samples.py", *source, "--out", WORK / "samples.md")
    run("build_web_packs.py", *source, "--style-guide", guide, "--mode", "review", "--out-dir", packs)

    # 交稿已随样例提供；方括号是可翻译的选项，不是脚本标记。
    qa = ("--packs-dir", packs, "--strict-newline", "--ignore-bracket-labels", "--audit-guide", guide,
          "--strict-guide", "--samples-meta", WORK / "samples.meta.json")
    run("qa_check.py", *qa, "--trans-dir", v1, "--report", WORK / "qa_v1.json", "--compare-baseline",
        "--render-diff", WORK / "01_pilot.md")
    style = ("--packs-dir", packs, "--terms", EXAMPLES / "sample_terms.json", "--worldview", "non-cn")
    run("style_lint.py", *style, "--trans-dir", v1, "--report", WORK / "style_lint.json",
        "--render-md", WORK / "style_lint.md")
    warnings = read(WORK / "qa_v1.json")["packs"][0]["warnings"]
    findings = read(WORK / "style_lint.json")["findings"]
    if [(w["uid"], w["code"]) for w in warnings] != [("2002", "W_TERM_MISSING")]:
        raise SystemExit("第一版应提示 2002 的地名不一致。")
    if [(f["uid"], f["code"]) for f in findings] != [("2004", "L_TRANSLATIONESE")]:
        raise SystemExit("第一版应提示 2004 的“进行检查”偏书面。")

    run("build_web_packs.py", *source, "--style-guide", guide, "--mode", "audit",
        "--drafts-dir", v1, "--out-dir", WORK / "audit_packs")
    shutil.copyfile(EXAMPLES / "sample_audit.json", audit / "pack_001_audit.json")
    run("qa_check.py", "--packs-dir", WORK / "audit_packs", "--audit-dir", audit)

    # 模拟已经做完的人审：采纳 2002、2004，保留 2005。不能直接应用全部二审建议。
    run("render_script.py", "export", "--packs-dir", packs, "--trans-dir", v1, "--out", WORK / "v1.md")
    apply = ("apply", "--manifest", WORK / "v1.manifest.json", "--patch", EXAMPLES / "accepted.json",
             "--target", v1, "--out", v2)
    run("render_script.py", *apply, "--dry-run", "--render-review", WORK / "02_planned.md")
    run("render_script.py", *apply, "--render-review", WORK / "03_applied.md")
    run("qa_check.py", *qa, "--trans-dir", v2, "--report", WORK / "qa_v2.json")
    run("style_lint.py", *style, "--trans-dir", v2, "--report", WORK / "style_v2.json")
    run("render_script.py", "export", "--packs-dir", packs, "--trans-dir", v2,
        "--include-source", "--out", WORK / "04_final.md")

    summary = read(audit / "audit_summary.json")
    if (summary["checked_count"], summary["must_fix"], summary["polish"]) != (5, 1, 2):
        raise SystemExit("二审应覆盖 5 条，包含 1 项必改和 2 项润色。")
    before, after = (read(d / "pack_001_out.json") for d in (v1, v2))
    suggestions = {item["uid"]: item["suggestion"] for item in read(EXAMPLES / "sample_audit.json")["findings"]}
    changes = {uid: after[uid] for uid in before if before[uid] != after[uid]}
    if changes != {uid: suggestions[uid] for uid in ("2002", "2004")}:
        raise SystemExit("实改应只采纳 2002、2004 的建议。")
    if read(WORK / "qa_v2.json")["total_warnings"] or read(WORK / "style_v2.json")["summary"]["total_findings"]:
        raise SystemExit("合稿后仍有质检或风格提示，请查看新版报告。")
    run("qa_check.py", *qa, "--trans-dir", v2, "--report", WORK / "qa_export.json",
        "--export-pz", WORK / "export", "--export-stage", "1")
    print("\n离线样例：5 条交稿，3 项预设建议，实际改动 2 条。未调用模型，未上传。")
    print(f"依次查看 {WORK} 下的 01_pilot.md → audit/audit_report.md → 02_planned.md → 03_applied.md → 04_final.md")


if __name__ == "__main__":
    main()
