#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_playtest_companion.py — 试玩反馈伴侣（M1）及 capture_window.py 扩展离线回归单测。"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

_TOOLS_DIR = Path(__file__).resolve().parent.parent.parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import capture_window  # noqa: E402
from playtest_companion import app as companion_app  # noqa: E402
from playtest_companion import config as cfg_mod  # noqa: E402
from playtest_companion import editor_ui  # noqa: E402
from playtest_companion import log_tailer  # noqa: E402
from playtest_companion import storage  # noqa: E402
from playtest_companion import window_tracker  # noqa: E402


class TestCaptureWindowExtensions(unittest.TestCase):
    def test_compute_client_crop_box_normal_and_shadow(self) -> None:
        # 典型 Win10/11 窗口：左右下各有 8px 阴影，顶部 31px 标题栏
        crop = capture_window.compute_client_crop_box((100, 100, 1116, 739), (108, 131, 1108, 731))
        self.assertEqual(crop, (8, 31, 1008, 631))

    def test_compute_client_crop_box_borderless_and_edge_cases(self) -> None:
        # 无边框全屏：客户区与外框完全重合
        self.assertEqual(
            capture_window.compute_client_crop_box((0, 0, 1920, 1080), (0, 0, 1920, 1080)),
            (0, 0, 1920, 1080),
        )
        # 客户区略微越界时安全钳位
        self.assertEqual(
            capture_window.compute_client_crop_box((10, 10, 210, 110), (5, 5, 220, 120)),
            (0, 0, 200, 100),
        )
        # 退化/最小化窗口返回 None
        self.assertIsNone(capture_window.compute_client_crop_box((0, 0, 0, 0), (0, 0, 0, 0)))
        self.assertIsNone(capture_window.compute_client_crop_box((10, 10, 100, 100), (50, 50, 50, 80)))

    def test_is_suspected_black_frame(self) -> None:
        pure_black = Image.new("RGB", (320, 180), (0, 0, 0))
        near_black = Image.new("RGB", (320, 180), (2, 2, 2))
        self.assertTrue(capture_window.is_suspected_black_frame(pure_black))
        self.assertTrue(capture_window.is_suspected_black_frame(near_black))

        # 黑底上画一个亮色 UI 框 -> 应判为正常非黑屏
        dark_with_ui = Image.new("RGB", (320, 180), (0, 0, 0))
        ImageDraw.Draw(dark_with_ui).rectangle([60, 40, 260, 140], fill=(180, 180, 200))
        self.assertFalse(capture_window.is_suspected_black_frame(dark_with_ui))

        solid_white = Image.new("RGB", (320, 180), (255, 255, 255))
        self.assertFalse(capture_window.is_suspected_black_frame(solid_white))

    def test_enable_dpi_awareness_callable(self) -> None:
        mode = capture_window.enable_dpi_awareness()
        self.assertIsInstance(mode, str)
        self.assertTrue(bool(mode))

    def test_cli_backward_compatibility_missing_window_exit_2(self) -> None:
        script = _TOOLS_DIR / "capture_window.py"
        with tempfile.TemporaryDirectory() as tmp:
            out_png = Path(tmp) / "smoke.png"
            proc = subprocess.run(
                [sys.executable, str(script), "--title", "__NON_EXISTENT_WINDOW_TITLE_99999__", "--out", str(out_png)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("找不到窗口", proc.stderr)


class TestConfigAndResolution(unittest.TestCase):
    def test_ensure_local_config_and_load_save_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "local" / "playtest_companion.local.json"
            p1, created1 = cfg_mod.ensure_local_config(cfg_path)
            self.assertTrue(created1)
            self.assertEqual(p1, cfg_path)
            self.assertTrue(cfg_path.is_file())

            # 修改后再调 ensure_local_config 不应覆盖
            loaded = cfg_mod.load_config(cfg_path)
            loaded["hotkey"] = "Ctrl+Shift+A"
            cfg_mod.save_config(loaded, cfg_path)

            _, created2 = cfg_mod.ensure_local_config(cfg_path)
            self.assertFalse(created2)
            reloaded = cfg_mod.load_config(cfg_path)
            self.assertEqual(reloaded["hotkey"], "Ctrl+Shift+A")

    def test_expand_windows_path(self) -> None:
        env = {"APPDATA": r"X:\MockProfile\AppData\Roaming", "USERPROFILE": r"X:\MockProfile"}
        res1 = cfg_mod.expand_windows_path("%APPDATA%/Godot/logs/godot.log", env=env)
        self.assertEqual(res1, r"X:\MockProfile\AppData\Roaming/Godot/logs/godot.log")
        # 不区分大小写
        res2 = cfg_mod.expand_windows_path("%appdata%/Godot/godot.log", env=env)
        self.assertEqual(res2, r"X:\MockProfile\AppData\Roaming/Godot/godot.log")
        # 未知变量原样保留
        res3 = cfg_mod.expand_windows_path("%UNKNOWN_VAR%/a.log", env=env)
        self.assertEqual(res3, "%UNKNOWN_VAR%/a.log")

    def test_parse_hotkey(self) -> None:
        self.assertEqual(cfg_mod.parse_hotkey("Alt+Q"), (cfg_mod.MOD_ALT, ord("Q"), "Alt+Q"))
        self.assertEqual(
            cfg_mod.parse_hotkey("ctrl+shift+a"),
            (cfg_mod.MOD_CONTROL | cfg_mod.MOD_SHIFT, ord("A"), "Ctrl+Shift+A"),
        )
        self.assertEqual(cfg_mod.parse_hotkey("F10"), (0, 0x79, "F10"))
        self.assertEqual(
            cfg_mod.parse_hotkey("Ctrl+Alt+F12"),
            (cfg_mod.MOD_CONTROL | cfg_mod.MOD_ALT, 0x7B, "Ctrl+Alt+F12"),
        )
        # 拒绝无修饰键的裸字母
        with self.assertRaises(cfg_mod.ConfigError):
            cfg_mod.parse_hotkey("Q")
        # 拒绝非法键名
        with self.assertRaises(cfg_mod.ConfigError):
            cfg_mod.parse_hotkey("Alt+NotAKey")

    def test_parse_worktree_and_resolve_feedback_root(self) -> None:
        porcelain = (
            "worktree D:/Workspace/localization\n"
            "HEAD 1111111\n"
            "branch refs/heads/main\n\n"
            "worktree D:/Workspace/worktrees/sample-rpg\n"
            "HEAD 2222222\n"
            "branch refs/heads/codex/sample-rpg\n\n"
            "worktree D:/stale\n"
            "HEAD 3333333\n"
            "branch refs/heads/codex/stale\n"
            "prunable gitdir file points to non-existent location\n"
        )
        wt = cfg_mod.parse_worktree_porcelain(porcelain)
        self.assertIn("codex/sample-rpg", wt)
        self.assertNotIn("codex/stale", wt)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sidecar_wt = tmp_path / "wt_strat"
            sidecar_file = sidecar_wt / "Sample Strategy" / "game" / "localization.local.json"
            sidecar_file.parent.mkdir(parents=True, exist_ok=True)
            sidecar_file.write_text(json.dumps({"workspace_root": str(tmp_path / "strat_ws")}), encoding="utf-8")

            reg = {
                "schema_version": 1,
                "projects": [
                    {
                        "project_id": "sample-rpg",
                        "project_path": "Sample RPG",
                        "root_locator": {
                            "type": "worktree_branch",
                            "branch": "codex/sample-rpg",
                            "root_relative": "Sample RPG/game",
                        },
                    },
                    {
                        "project_id": "sample-vn",
                        "project_path": "Sample VN",
                        "root_locator": {"type": "environment", "environment": "SAMPLE_VN_LOCAL_DATA_ROOT"},
                    },
                    {
                        "project_id": "sample-strategy",
                        "project_path": "Sample Strategy",
                        "root_locator": {
                            "type": "sidecar",
                            "branch": "codex/sample-strategy",
                            "sidecar_relative": "Sample Strategy/game/localization.local.json",
                            "json_key": "workspace_root",
                        },
                    },
                ],
            }
            reg_path = tmp_path / "local_asset_roots.json"
            reg_path.write_text(json.dumps(reg), encoding="utf-8")

            wt_map = {
                "codex/sample-rpg": tmp_path / "wt_rpg",
                "codex/sample-strategy": sidecar_wt,
            }
            # 1) worktree_branch 自动解析
            fb1 = cfg_mod.resolve_feedback_root(
                {"project_id": "sample-rpg", "feedback_root": ""},
                main_root=tmp_path,
                registry_path=reg_path,
                worktrees=wt_map,
            )
            self.assertEqual(fb1, (tmp_path / "wt_rpg" / "Sample RPG" / "game" / "playtest_feedback").resolve(strict=False))

            # 2) environment 自动解析
            fb2 = cfg_mod.resolve_feedback_root(
                {"project_id": "sample-vn"},
                main_root=tmp_path,
                registry_path=reg_path,
                worktrees=wt_map,
                env={"SAMPLE_VN_LOCAL_DATA_ROOT": str(tmp_path / "vn_local")},
            )
            self.assertEqual(fb2, (tmp_path / "vn_local" / "playtest_feedback").resolve(strict=False))

            # 3) sidecar 自动解析
            fb3 = cfg_mod.resolve_feedback_root(
                {"project_id": "sample-strategy"},
                main_root=tmp_path,
                registry_path=reg_path,
                worktrees=wt_map,
            )
            self.assertEqual(fb3, (tmp_path / "strat_ws" / "playtest_feedback").resolve(strict=False))

            # 4) 显式 feedback_root 优先覆盖
            fb4 = cfg_mod.resolve_feedback_root(
                {"project_id": "sample-rpg", "feedback_root": "%CUSTOM_DIR%/fb"},
                env={"CUSTOM_DIR": str(tmp_path / "override")},
            )
            self.assertEqual(fb4, (tmp_path / "override" / "fb").resolve(strict=False))

    def test_upsert_game_entry(self) -> None:
        cfg = {"schema_version": 1, "games": []}
        cfg_mod.upsert_game_entry(
            cfg,
            {
                "project_id": "sample-rpg",
                "display_name": "Sample RPG",
                "match": {"exe_names": ["Sample RPG.exe"], "title_contains": ["Sample RPG"]},
            },
        )
        cfg_mod.upsert_game_entry(
            cfg,
            {
                "project_id": "sample-rpg",
                "display_name": "Sample RPG",
                "match": {"exe_names": ["sample rpg.exe", "SampleRPG_Debug.exe"], "title_contains": ["SR"]},
            },
        )
        self.assertEqual(len(cfg["games"]), 1)
        self.assertEqual(cfg["games"][0]["match"]["exe_names"], ["Sample RPG.exe", "SampleRPG_Debug.exe"])
        self.assertEqual(cfg["games"][0]["match"]["title_contains"], ["Sample RPG", "SR"])


class TestWindowTracker(unittest.TestCase):
    def setUp(self) -> None:
        self.games = [
            {
                "project_id": "sample-rpg",
                "display_name": "Sample RPG",
                "match": {"exe_names": ["Sample RPG.exe"], "title_contains": ["Sample RPG"]},
            },
            {
                "project_id": "sample-sim",
                "display_name": "Sample Sim",
                "match": {"exe_names": ["Sample Sim.exe"]},
            },
        ]

    def test_match_game_rejects_browser_tab_and_own_pid(self) -> None:
        game_win = {"hwnd": 1, "pid": 100, "is_valid": True, "exe": "sample rpg.exe", "title": "Sample RPG v1.0"}
        chrome_win = {"hwnd": 2, "pid": 200, "is_valid": True, "exe": "chrome.exe", "title": "Sample RPG - SteamDB"}
        self.assertIsNotNone(window_tracker.match_game(game_win, self.games, own_pid=999))
        # Chrome 标题含游戏名但进程名不符 -> 必须拒绝
        self.assertIsNone(window_tracker.match_game(chrome_win, self.games, own_pid=999))
        # 自身进程窗口永远不匹配
        self.assertIsNone(window_tracker.match_game(game_win, self.games, own_pid=100))

    def test_lock_retention_switch_minimize_and_loss(self) -> None:
        wins = {
            10: {"hwnd": 10, "pid": 1001, "is_valid": True, "is_visible": True, "is_minimized": False, "exe": "Sample RPG.exe", "title": "Sample RPG", "client_size": (1920, 1080)},
            20: {"hwnd": 20, "pid": 2002, "is_valid": True, "is_visible": True, "is_minimized": False, "exe": "chrome.exe", "title": "Sample RPG Wiki - Chrome", "client_size": (1600, 900)},
            30: {"hwnd": 30, "pid": 3003, "is_valid": True, "is_visible": True, "is_minimized": False, "exe": "Sample Sim.exe", "title": "Sample Sim", "client_size": (1280, 720)},
            40: {"hwnd": 40, "pid": 4004, "is_valid": True, "is_visible": True, "is_minimized": False, "exe": "UnknownGame.exe", "title": "Unknown Indie", "client_size": (1280, 720)},
        }
        fg = [40]
        tracker = window_tracker.WindowTracker(
            self.games,
            own_pid=9999,
            get_foreground_hwnd_fn=lambda: fg[0],
            get_window_info_fn=lambda h: wins[h],
            enum_visible_hwnds_fn=lambda: list(wins.keys()),
        )

        # 未锁定且前台未登记 -> 返回 unregistered
        t0 = tracker.resolve_capture_target()
        self.assertEqual(t0["status"], "unregistered")
        self.assertEqual(t0["hwnd"], 40)

        # 切入 Sample RPG -> 自动锁定
        fg[0] = 10
        t1 = tracker.resolve_capture_target()
        self.assertEqual(t1["status"], "ready")
        self.assertEqual(t1["hwnd"], 10)
        self.assertEqual(t1["game"]["project_id"], "sample-rpg")

        # 切到浏览器 -> 保持锁定 Sample RPG 不释放！
        fg[0] = 20
        t2 = tracker.resolve_capture_target()
        self.assertEqual(t2["status"], "ready")
        self.assertEqual(t2["hwnd"], 10)

        # 锁定游戏被最小化 -> 报告 minimized 且保留锁
        wins[10]["is_minimized"] = True
        t3 = tracker.resolve_capture_target()
        self.assertEqual(t3["status"], "minimized")
        self.assertEqual(tracker.locked_hwnd, 10)
        wins[10]["is_minimized"] = False

        # 切入第二款已登记游戏 -> 自动切换锁定
        fg[0] = 30
        t4 = tracker.resolve_capture_target()
        self.assertEqual(t4["status"], "ready")
        self.assertEqual(t4["hwnd"], 30)
        self.assertEqual(t4["game"]["project_id"], "sample-sim")

        # 锁定句柄失效 -> 自动释放锁定
        wins[30]["is_valid"] = False
        fg[0] = 40
        t5 = tracker.resolve_capture_target()
        self.assertEqual(t5["status"], "unregistered")
        self.assertIsNone(tracker.locked_hwnd)


class TestLogTailer(unittest.TestCase):
    def test_tail_unchanged_delta_rotate_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "godot.log"
            tailer = log_tailer.LogTailer()

            # 缺失文件：降级不抛异常
            missing = tailer.sample_sources([{"name": "godot_log", "path": str(log_path)}])
            self.assertEqual(missing["mode"], "missing")
            self.assertIsNotNone(missing["error"])

            # 首次采样 -> tail 模式 + 关键词计数 + tail_lines 截断
            lines = [f"INFO line {i}" for i in range(1, 21)]
            lines.append("ERROR: Missing font glyph for '龥'")
            lines.append("SCRIPT ERROR: NullReferenceException in ui.gd")
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            r1 = tailer.sample_sources([{"name": "godot_log", "path": str(log_path), "tail_lines": 5}])
            self.assertEqual(r1["mode"], "tail")
            self.assertEqual(r1["lines"], 5)
            self.assertEqual(r1["error_keyword_hits"], 2)

            # 无变化 -> unchanged
            r2 = tailer.sample_sources([{"name": "godot_log", "path": str(log_path), "tail_lines": 5}])
            self.assertEqual(r2["mode"], "unchanged")
            self.assertEqual(r2["content"], "")
            self.assertEqual(r2["lines"], 0)

            # 正常追加 -> delta 模式，仅取新增行
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write("INFO click tooltip\nException: layout overflow\n")
            r3 = tailer.sample_sources([{"name": "godot_log", "path": str(log_path), "tail_lines": 10}])
            self.assertEqual(r3["mode"], "delta")
            self.assertEqual(r3["lines"], 2)
            self.assertEqual(r3["error_keyword_hits"], 1)
            self.assertNotIn("INFO line 20", r3["content"])

            # 文件轮转截断（变短） -> 自动回退 tail 模式
            log_path.write_text("INFO restarted\n", encoding="utf-8")
            r4 = tailer.sample_sources([{"name": "godot_log", "path": str(log_path), "tail_lines": 10}])
            self.assertEqual(r4["mode"], "tail")
            self.assertEqual(r4["lines"], 1)
            self.assertIn("INFO restarted", r4["content"])

            # 字节预算截断
            big_text = "".join(f"INFO payload line {i:04d} " + ("X" * 80) + "\n" for i in range(100))
            log_path.write_text(big_text, encoding="utf-8")
            tailer.reset()
            r5 = tailer.sample_sources(
                [{"name": "godot_log", "path": str(log_path), "tail_lines": 200}],
                max_bytes=1024,
            )
            self.assertLessEqual(len(r5["content"].encode("utf-8")), 1024)
            self.assertIn("line 0099", r5["content"])


class TestHeadlessEditorAndRendering(unittest.TestCase):
    def test_coordinate_transforms(self) -> None:
        dw, dh, scale = editor_ui.compute_display_geometry(1920, 1080, 960, 600)
        self.assertEqual((dw, dh), (960, 540))
        self.assertAlmostEqual(scale, 0.5, places=4)

        ix, iy = editor_ui.canvas_to_image(480, 270, scale, 1920, 1080)
        self.assertAlmostEqual(ix, 960.0, places=2)
        self.assertAlmostEqual(iy, 540.0, places=2)

        cx, cy = editor_ui.image_to_canvas(ix, iy, scale)
        self.assertAlmostEqual(cx, 480.0, places=2)
        self.assertAlmostEqual(cy, 270.0, places=2)

        # 超界坐标钳位
        self.assertEqual(editor_ui.canvas_to_image(-20, 9999, scale, 1920, 1080), (0.0, 1080.0))

    def test_render_annotations_and_summary(self) -> None:
        base = Image.new("RGB", (640, 360), (24, 32, 48))
        base_bytes_before = base.tobytes()
        shapes = [
            {"type": "rect", "x1": 40, "y1": 30, "x2": 220, "y2": 140, "color": "#FF2D2D", "width": 3},
            {"type": "arrow", "x1": 350, "y1": 240, "x2": 225, "y2": 145, "color": "#FFD600", "width": 4},
            {"type": "brush", "points": [(400, 50), (430, 80), (470, 65)], "color": "#39E600", "width": 3},
            {"type": "text", "x": 45, "y": 150, "text": "浮窗超框/缺字", "color": "#00D8FF", "width": 3},
        ]

        counts, texts = editor_ui.summarize_annotations(shapes)
        self.assertEqual(counts, {"rect": 1, "arrow": 1, "brush": 1, "text": 1})
        self.assertEqual(texts, ["浮窗超框/缺字"])

        rendered = editor_ui.render_annotations(base, shapes)
        self.assertEqual(rendered.size, base.size)
        self.assertEqual(rendered.mode, "RGB")
        # 原图不可被原地篡改
        self.assertEqual(base.tobytes(), base_bytes_before)
        # 渲染结果必须有可见绘制像素
        self.assertNotEqual(rendered.tobytes(), base_bytes_before)


class TestStorageAndGitSafety(unittest.TestCase):
    def test_check_git_ignored_blocks_tracked_and_allows_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            (repo / ".gitignore").write_text("Sample RPG/game/**\n", encoding="utf-8")

            ignored_dir = repo / "Sample RPG" / "game" / "playtest_feedback"
            chk_ok = storage.check_git_ignored(ignored_dir)
            self.assertTrue(chk_ok["in_git_repo"])
            self.assertTrue(chk_ok["ignored"])
            self.assertTrue(chk_ok["safe"])

            tracked_dir = repo / "Sample RPG" / "notes" / "playtest_feedback"
            chk_bad = storage.check_git_ignored(tracked_dir)
            self.assertTrue(chk_bad["in_git_repo"])
            self.assertFalse(chk_bad["ignored"])
            self.assertFalse(chk_bad["safe"])

            img = Image.new("RGB", (200, 100), (50, 60, 70))
            with self.assertRaises(storage.GitSafetyError):
                storage.save_feedback_entry(
                    feedback_root=tracked_dir,
                    project_id="sample-rpg",
                    game_name="Sample RPG",
                    raw_image=img,
                    window_info={"title": "Sample RPG", "exe": "Sample RPG.exe", "client_size": (200, 100), "dpi_scale": 1.0},
                    enforce_git_ignore=True,
                )

    def test_save_feedback_entry_schema_and_sequence_continuity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fb_root = Path(tmp) / "playtest_feedback"
            tz = timezone(timedelta(hours=8))
            dt = datetime(2026, 12, 26, 21, 14, 8, tzinfo=tz)
            img = Image.new("RGB", (320, 180), (40, 70, 110))
            win = {"title": "Sample RPG", "exe": "Sample RPG.exe", "client_size": (1920, 1080), "dpi_scale": 1.25}

            # 第 1 条：带标注 + 日志增量
            shapes = [
                {"type": "rect", "x1": 10, "y1": 10, "x2": 100, "y2": 80, "color": "#FF2D2D", "width": 3},
                {"type": "text", "x": 15, "y": 90, "text": "超框", "color": "#FF2D2D", "width": 3},
            ]
            r1 = storage.save_feedback_entry(
                feedback_root=fb_root,
                project_id="sample-rpg",
                game_name="Sample RPG",
                raw_image=img,
                window_info=win,
                captured_at=dt,
                note="右侧技能浮窗断行太碎",
                shapes=shapes,
                log_result={"source": "godot_log", "mode": "delta", "lines": 2, "error_keyword_hits": 1, "content": "ERROR x\nINFO y\n"},
                enforce_git_ignore=True,
            )
            self.assertEqual(r1["issue_id"], "2026-12-26-001")
            self.assertTrue(r1["raw_path"].is_file())
            self.assertIsNotNone(r1["annotated_path"])
            self.assertTrue(r1["annotated_path"].is_file())
            self.assertIsNotNone(r1["log_path"])
            self.assertTrue(r1["log_path"].is_file())

            rec1 = r1["record"]
            self.assertEqual(rec1["schema_version"], 1)
            self.assertEqual(rec1["capture"]["raw_image"], "images/001_raw.png")
            self.assertEqual(rec1["capture"]["annotated_image"], "images/001_annotated.png")
            self.assertTrue(rec1["capture"]["has_annotations"])
            self.assertEqual(rec1["canvas_texts"], ["超框"])
            self.assertEqual(rec1["annotations_count"], {"rect": 1, "arrow": 0, "brush": 0, "text": 1})
            self.assertEqual(rec1["log_capture"]["tail_file"], "logs/001_tail.log")
            self.assertEqual(rec1["log_capture"]["mode"], "delta")
            self.assertEqual(rec1["log_capture"]["error_keyword_hits"], 1)
            self.assertEqual(rec1["status"], "open")

            # 第 2 条：无标注 + 日志无变化 -> 仅写 raw，不写 annotated 与 log
            r2 = storage.save_feedback_entry(
                feedback_root=fb_root,
                project_id="sample-rpg",
                game_name="Sample RPG",
                raw_image=img,
                window_info=win,
                captured_at=dt.replace(minute=16),
                note="",
                shapes=[],
                log_result={"source": "godot_log", "mode": "unchanged", "lines": 0, "error_keyword_hits": 0, "content": ""},
                enforce_git_ignore=True,
            )
            self.assertEqual(r2["issue_id"], "2026-12-26-002")
            self.assertTrue(r2["raw_path"].is_file())
            self.assertIsNone(r2["annotated_path"])
            self.assertFalse((r2["day_dir"] / "images" / "002_annotated.png").exists())
            self.assertIsNone(r2["log_path"])
            self.assertFalse(r2["record"]["capture"]["has_annotations"])

            # 验证 jsonl 两行与 INDEX.md 内容
            jsonl_lines = (r1["day_dir"] / "issues.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(jsonl_lines), 2)
            self.assertEqual(json.loads(jsonl_lines[0])["id"], "2026-12-26-001")
            self.assertEqual(json.loads(jsonl_lines[1])["id"], "2026-12-26-002")

            index_md = (r1["day_dir"] / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("右侧技能浮窗断行太碎", index_md)
            self.assertIn("画布: 超框", index_md)
            self.assertIn("`002`", index_md)

            # 模拟当日重启续编：下一序号应为 3
            self.assertEqual(storage.next_sequence_number(r1["day_dir"]), 3)


class TestAppCLI(unittest.TestCase):
    def test_cli_init_check_and_headless_selftest(self) -> None:
        self.assertEqual(companion_app.main(["--headless-selftest"]), 0)
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "playtest_companion.local.json"
            self.assertEqual(companion_app.main(["--config", str(cfg_path), "--init-config"]), 0)
            self.assertTrue(cfg_path.is_file())

            # 修改为临时目录以便离线 --check-config 独立于宿主机 worktree 状态
            data = cfg_mod.load_config(cfg_path)
            self.assertEqual(data["hotkey_scope"], "foreground_game")
            data["games"][0]["feedback_root"] = str(Path(tmp) / "fb_out")
            cfg_mod.save_config(data, cfg_path)
            self.assertEqual(companion_app.main(["--config", str(cfg_path), "--check-config"]), 0)

            # 非法 hotkey_scope 应报错
            data["hotkey_scope"] = "invalid_mode"
            cfg_mod.save_config(data, cfg_path)
            with self.assertRaises(cfg_mod.ConfigError):
                cfg_mod.load_config(cfg_path)

    def test_foreground_scope_hotkey_and_tray_dynamic_toggle(self) -> None:
        ex_cfg = cfg_mod.load_config(cfg_mod.get_example_config_path(), auto_init=False)
        games = ex_cfg["games"]
        game_win = {"hwnd": 101, "pid": 5001, "is_valid": True, "is_visible": True, "is_minimized": False, "exe": "sample_rpg_windows.exe", "title": "Sample RPG", "client_size": (1920, 1080), "dpi_scale": 1.0}
        browser_win = {"hwnd": 202, "pid": 6002, "is_valid": True, "is_visible": True, "is_minimized": False, "exe": "chrome.exe", "title": "Sample RPG - Chrome", "client_size": (1920, 1080), "dpi_scale": 1.0}
        fg = [202]
        wins = {101: game_win, 202: browser_win}
        tracker = window_tracker.WindowTracker(
            games,
            own_pid=9999,
            get_foreground_hwnd_fn=lambda: fg[0],
            get_window_info_fn=lambda h: wins[h],
            enum_visible_hwnds_fn=lambda: [101, 202],
        )

        # 浏览器在前台 -> foreground_game 模式下不占热键，running_game 模式下占热键
        self.assertFalse(tracker.should_enable_hotkey("foreground_game"))
        self.assertTrue(tracker.should_enable_hotkey("running_game"))
        self.assertTrue(tracker.should_enable_hotkey("always"))

        # 切入游戏前台 -> 立即激活热键并锁定
        fg[0] = 101
        self.assertTrue(tracker.should_enable_hotkey("foreground_game"))
        self.assertEqual(tracker.locked_hwnd, 101)

        # 切回浏览器 -> 热键立即让出，但游戏仍保持锁定（方便托盘手动抓）
        fg[0] = 202
        self.assertFalse(tracker.should_enable_hotkey("foreground_game"))
        self.assertEqual(tracker.locked_hwnd, 101)

        if sys.platform == "win32":
            import os
            import time

            hicon = companion_app.create_custom_tray_icon(32)
            self.assertNotEqual(hicon, 0)
            companion_app._user32.DestroyIcon(hicon)

            unique_mutex = f"Local\\PlaytestCompanionTestMutex_{os.getpid()}"
            ok1, h1 = companion_app.acquire_single_instance_mutex(unique_mutex)
            ok2, h2 = companion_app.acquire_single_instance_mutex(unique_mutex)
            self.assertTrue(ok1)
            self.assertFalse(ok2)
            self.assertEqual(h2, 0)
            companion_app.release_single_instance_mutex(h1)

            active_flag = [False]
            errs: list[str] = []
            svc = companion_app.Win32TrayHotkeyService(
                hotkey_str="Ctrl+Alt+Shift+F21",
                on_hotkey=lambda: None,
                on_poll=lambda: None,
                on_menu_action=lambda _a: None,
                get_status_label=lambda: "单测",
                on_hotkey_error=lambda m: errs.append(m),
                should_enable_hotkey=lambda: active_flag[0],
            )
            svc.start()
            try:
                self.assertFalse(svc.hotkey_registered)
                active_flag[0] = True
                svc.request_sync_hotkey()
                time.sleep(0.12)
                self.assertTrue(svc.hotkey_registered)
                active_flag[0] = False
                svc.request_sync_hotkey()
                time.sleep(0.12)
                self.assertFalse(svc.hotkey_registered)
                self.assertEqual(errs, [])
            finally:
                svc.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
