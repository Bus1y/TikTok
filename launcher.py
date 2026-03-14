"""
YT × TikTok Bot — Launcher
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent
VENV_DIR = PROJECT_ROOT / ".venv"
VENV_PYTHON = VENV_DIR / "Scripts" / "python.exe"
VENV_PYTHONW = VENV_DIR / "Scripts" / "pythonw.exe"
REQUIREMENTS_FILE = PROJECT_ROOT / "requirements.txt"
STORAGE_DIR = PROJECT_ROOT / "storage"
RUNTIME_DIR = STORAGE_DIR / "runtime"
LOGS_DIR = STORAGE_DIR / "logs"
BOOTSTRAP_STATE_FILE = RUNTIME_DIR / "bootstrap-state.json"
MANIFEST_FILE = RUNTIME_DIR / "launcher-manifest.json"
BOOTSTRAP_LOG_FILE = LOGS_DIR / "launcher-bootstrap.log"
BOOTSTRAP_FLAG = "--managed-launch"
MAX_COMMAND_PREVIEW_LENGTH = 88
PROGRESS_BAR_WIDTH = 24
PROGRESS_FRAMES = ("|", "/", "-", "\\")
_PROGRESS_STATE = {"percent": 0, "frame": 0}


@dataclass(slots=True)
class ProcessSpec:
    key: str
    title: str
    icon: str
    command: list[str]
    pid_file: Path
    log_file: Path
    markers: tuple[str, ...]


@dataclass(slots=True)
class StopResult:
    pid: int
    title: str
    source: str
    status: str
    command_preview: str


@dataclass(slots=True)
class StartResult:
    spec: ProcessSpec
    pid: int
    alive: bool
    status: str


def main() -> int:
    if BOOTSTRAP_FLAG not in sys.argv:
        return _bootstrap_and_reexec()
    return _managed_main()


# ---------------------------------------------------------------------------
# Bootstrap phase (runs with system Python to ensure venv exists)
# ---------------------------------------------------------------------------

def _bootstrap_and_reexec() -> int:
    _ensure_runtime_dirs()
    _bootstrap_log_write(f"Bootstrap started at {int(time.time())}")
    _render_bootstrap_progress(5, "подготовка")

    venv_created = False
    if not VENV_PYTHON.exists():
        _render_bootstrap_progress(12, "создаю venv")
        _run_bootstrap_command([sys.executable, "-m", "venv", str(VENV_DIR)])
        venv_created = True

    requirements_hash = _file_sha256(REQUIREMENTS_FILE)
    bootstrap_state = _load_json_file(BOOTSTRAP_STATE_FILE)
    should_sync = venv_created or bootstrap_state.get("requirements_sha256") != requirements_hash

    if should_sync:
        if venv_created:
            _render_bootstrap_progress(24, "обновляю pip")
            _run_bootstrap_command([str(VENV_PYTHON), "-m", "pip", "install", "--upgrade", "pip"])
        _render_bootstrap_progress(42, "синхронизирую зависимости")
        _run_bootstrap_command([str(VENV_PYTHON), "-m", "pip", "install", "-r", str(REQUIREMENTS_FILE)])
        BOOTSTRAP_STATE_FILE.write_text(
            json.dumps(
                {
                    "requirements_sha256": requirements_hash,
                    "venv_python": str(VENV_PYTHON),
                    "updated_at": int(time.time()),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    else:
        _render_bootstrap_progress(50, "окружение готово")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    _render_bootstrap_progress(58, "передаю запуск сервисам")
    return subprocess.call(
        [str(VENV_PYTHON), str(Path(__file__).resolve()), BOOTSTRAP_FLAG],
        cwd=PROJECT_ROOT,
        env=env,
    )


def _render_bootstrap_progress(percent: int, note: str = "") -> None:
    _render_progress(percent, note)


def _run_bootstrap_command(command: list[str]) -> None:
    _bootstrap_log_write(f"$ {' '.join(command)}")
    with BOOTSTRAP_LOG_FILE.open("a", encoding="utf-8") as log_stream:
        try:
            subprocess.run(
                command,
                cwd=PROJECT_ROOT,
                check=True,
                stdout=log_stream,
                stderr=subprocess.STDOUT,
            )
        except subprocess.CalledProcessError as error:
            print()
            print(f"Bootstrap failed. Check {BOOTSTRAP_LOG_FILE}")
            raise error


def _bootstrap_log_write(message: str) -> None:
    BOOTSTRAP_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with BOOTSTRAP_LOG_FILE.open("a", encoding="utf-8") as log_stream:
        log_stream.write(message + "\n")


# ---------------------------------------------------------------------------
# Managed phase (runs inside venv with rich available)
# ---------------------------------------------------------------------------

def _managed_main() -> int:
    import psutil
    diagnostics = _collect_diagnostics()
    process_specs = _build_process_specs()

    _render_managed_progress(64, "останавливаю старые процессы")
    stop_results = _stop_project_processes_quiet(process_specs, psutil)
    _ensure_runtime_dirs()
    _write_runtime_manifest(process_specs)
    _render_managed_progress(82, "запускаю сервисы")
    start_results = _start_processes_quiet(process_specs, psutil)
    _render_managed_progress(100, "готово")
    sys.stdout.write("\n")
    sys.stdout.flush()

    warnings = [label for label, _, status in diagnostics if status in ("warn", "error")]
    failed_services = [item.spec.title for item in start_results if not item.alive]
    if failed_services:
        _print_status_block(
            "error",
            [
                "Ошибка запуска",
                f"Не удалось поднять сервисы: {', '.join(failed_services)}",
                f"Логи: {LOGS_DIR}",
            ],
        )
    elif warnings:
        _print_status_block(
            "warn",
            [
                "Есть предупреждения",
                f"Проблемы среды: {', '.join(warnings)}",
                f"Логи: {LOGS_DIR}",
            ],
        )
    else:
        stopped_count = len([item for item in stop_results if item.status in {"stopped", "killed", "gone"}])
        _print_status_block(
            "ok",
            [
                "Готово",
                "Сервисы работают в фоне",
                f"Остановлено старых: {stopped_count}",
            ],
        )

    _monitor_runtime_until_enter()
    return 0

    from rich.align import Align
    from rich.console import Console
    from rich.live import Live
    from rich.panel import Panel
    from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
    from rich.rule import Rule
    from rich.table import Table
    from rich.text import Text

    console = Console()
    console.clear()

    # ── Phase 0: Animated header ───────────────────────────────────────────
    _render_animated_header(console)

    # ── Phase 1: Diagnostics ───────────────────────────────────────────────
    console.print()
    console.print(Rule("[bold bright_blue]Среда запуска[/bold bright_blue]", style="bright_blue"))
    console.print()
    diagnostics = _collect_diagnostics()
    _render_diagnostics(console, diagnostics)

    # ── Phase 2: Stop old processes ────────────────────────────────────────
    process_specs = _build_process_specs()
    console.print()
    console.print(Rule("[bold yellow]Остановка процессов[/bold yellow]", style="yellow"))
    console.print()

    stop_results = _stop_project_processes_animated(process_specs, psutil, console)

    # ── Phase 3: Write manifest ────────────────────────────────────────────
    _ensure_runtime_dirs()
    _write_runtime_manifest(process_specs)

    # ── Phase 4: Start services ────────────────────────────────────────────
    console.print()
    console.print(Rule("[bold bright_green]Запуск сервисов[/bold bright_green]", style="bright_green"))
    console.print()

    start_results = _start_processes_animated(process_specs, psutil, console)

    # ── Phase 5: Final summary ─────────────────────────────────────────────
    console.print()
    console.print(Rule("[bold white]Итог[/bold white]", style="white"))
    console.print()
    _render_final_summary(console, diagnostics, stop_results, start_results)

    console.print()
    console.input("[dim]Нажмите [bold]Enter[/bold] чтобы закрыть launcher (сервисы продолжат работу в фоне)...[/dim]")
    return 0


def _render_managed_progress(percent: int, note: str = "") -> None:
    _render_progress(percent, note)


def _render_progress(percent: int, note: str = "") -> None:
    safe_percent = max(1, min(percent, 100))
    current = int(_PROGRESS_STATE["percent"])

    if safe_percent < current:
        current = 0
        _PROGRESS_STATE["percent"] = 0

    if safe_percent == current:
        _write_progress_line(safe_percent, note)
        return

    for step in range(current + 1, safe_percent + 1):
        _PROGRESS_STATE["percent"] = step
        _write_progress_line(step, note)
        time.sleep(0.015 if safe_percent < 95 else 0.01)


def _write_progress_line(percent: int, note: str) -> None:
    frame_index = int(_PROGRESS_STATE["frame"])
    spinner = PROGRESS_FRAMES[frame_index % len(PROGRESS_FRAMES)]
    _PROGRESS_STATE["frame"] = frame_index + 1
    filled = max(0, min(PROGRESS_BAR_WIDTH, round((percent / 100) * PROGRESS_BAR_WIDTH)))
    bar = "#" * filled + "-" * (PROGRESS_BAR_WIDTH - filled)
    suffix = f"  {note}" if note else ""
    sys.stdout.write(f"\r  Запуск {spinner} [{bar}] {percent:>3}%{suffix}")
    sys.stdout.flush()


def _print_status_block(kind: str, lines: list[str]) -> None:
    palettes = {
        "ok": ("=", "+"),
        "warn": ("!", "!"),
        "error": ("X", "X"),
    }
    edge, bullet = palettes.get(kind, ("-", "-"))
    width = max(len(line) for line in lines) + 6
    print(edge * width)
    for line in lines:
        print(f"{bullet} {line}")
    print(edge * width)


def _monitor_runtime_until_enter() -> None:
    print()
    print("Живой лог бота. Нажмите Enter чтобы закрыть launcher...")

    if not sys.stdin or not sys.stdin.isatty():
        return

    log_path = LOGS_DIR / "bot.log"
    if not log_path.exists():
        try:
            input("Нажмите Enter чтобы закрыть launcher...")
        except EOFError:
            pass
        return

    if os.name != "nt":
        try:
            input("Нажмите Enter чтобы закрыть launcher...")
        except EOFError:
            pass
        return

    import msvcrt

    with log_path.open("r", encoding="utf-8", errors="ignore") as log_stream:
        log_stream.seek(0, os.SEEK_END)
        while True:
            had_output = False
            while True:
                line = log_stream.readline()
                if not line:
                    break
                if _should_show_runtime_line(line):
                    print("  " + _format_runtime_line(line))
                    had_output = True
            if msvcrt.kbhit():
                char = msvcrt.getwch()
                if char in ("\r", "\n"):
                    break
            time.sleep(0.2 if not had_output else 0.05)


def _should_show_runtime_line(line: str) -> bool:
    return (
        "app.bot.middlewares.activity_logging" in line
        or "bot_reply:" in line
        or "| ERROR |" in line
        or "| WARNING |" in line
    )


def _format_runtime_line(line: str) -> str:
    return line.rstrip()


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

_LOGO = r"""
 __   _________ __  ___  ______ _ ____  __              ____        __
 \ \ / /_  __/  \ \/ / |_  __/(_) __ )/ /___  _____   / __ )____  / /_
  \ V /  / /     \  /   / /  / / __  / / __ \/ ___/  / __  / __ \/ __/
   \_/  /_/      / /   / /  / / /_/ / / /_/ / /     / /_/ / /_/ / /_
                /_/   /_/  /_/_____/_/\____/_/     /_____/\____/\__/
"""

_GRADIENT = [
    "bright_cyan",
    "cyan",
    "bright_blue",
    "blue",
    "bright_magenta",
    "magenta",
    "bright_cyan",
]


def _render_animated_header(console) -> None:
    from rich.text import Text
    from rich.align import Align
    from rich.panel import Panel
    from rich.live import Live
    import time

    lines = [ln for ln in _LOGO.split("\n") if ln.strip()]
    total_frames = 16
    delay = 0.045

    with Live(console=console, refresh_per_second=30, transient=False) as live:
        for frame in range(total_frames + 1):
            revealed = max(1, int(len(lines) * frame / total_frames))
            text = Text()
            for i, line in enumerate(lines[:revealed]):
                color = _GRADIENT[i % len(_GRADIENT)]
                text.append(line + "\n", style=f"bold {color}")

            subtitle = Text()
            if frame == total_frames:
                subtitle.append("\n  YouTube  ×  TikTok  Bot  Launcher\n", style="bold white")
                subtitle.append("  Автоматический запуск, контроль и перезапуск сервисов", style="dim white")

            combined = Text.assemble(text, subtitle)
            panel = Panel(
                Align.center(combined),
                border_style="bright_blue",
                padding=(0, 2),
            )
            live.update(panel)
            if frame < total_frames:
                time.sleep(delay)

    console.print()


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------

def _collect_diagnostics() -> list[tuple[str, str, str]]:
    env_file = PROJECT_ROOT / ".env"
    ffmpeg_path = shutil.which("ffmpeg")
    venv_ok = VENV_PYTHON.exists()
    return [
        ("📁 Проект", str(PROJECT_ROOT), "info"),
        ("🐍 Python venv", str(VENV_PYTHON) if venv_ok else "не создан", "ok" if venv_ok else "warn"),
        ("📄 .env файл", "✔ найден" if env_file.exists() else "✘ не найден", "ok" if env_file.exists() else "error"),
        ("🎬 ffmpeg", f"✔ {ffmpeg_path}" if ffmpeg_path else "✘ не найден в PATH", "ok" if ffmpeg_path else "warn"),
    ]


def _render_diagnostics(console, diagnostics: list[tuple[str, str, str]]) -> None:
    from rich.table import Table

    table = Table(show_header=True, header_style="bold bright_blue", border_style="blue", show_edge=True, padding=(0, 1))
    table.add_column("Проверка", style="bold cyan", no_wrap=True, min_width=16)
    table.add_column("Значение", style="white")
    table.add_column("Статус", style="magenta", no_wrap=True, min_width=8)

    status_labels = {
        "ok":    "[bold green]  OK  [/bold green]",
        "warn":  "[bold yellow] WARN [/bold yellow]",
        "error": "[bold red] FAIL [/bold red]",
        "info":  "[bold cyan] INFO [/bold cyan]",
    }
    for label, value, status in diagnostics:
        table.add_row(label, value, status_labels.get(status, status))
    console.print(table)


# ---------------------------------------------------------------------------
# Process specs
# ---------------------------------------------------------------------------

def _build_process_specs() -> list[ProcessSpec]:
    return [
        ProcessSpec(
            key="telegram-bot",
            title="Telegram Bot",
            icon="🤖",
            command=[str(VENV_PYTHON), "-m", "app.main"],
            pid_file=RUNTIME_DIR / "telegram-bot.pid",
            log_file=LOGS_DIR / "telegram-bot-runtime.log",
            markers=("app.main",),
        ),
        ProcessSpec(
            key="mvp-worker",
            title="MVP Worker",
            icon="⚙",
            command=[str(VENV_PYTHON), str(PROJECT_ROOT / "scripts" / "run_mvp_worker.py")],
            pid_file=RUNTIME_DIR / "mvp-worker.pid",
            log_file=LOGS_DIR / "mvp-worker-runtime.log",
            markers=("scripts/run_mvp_worker.py", "scripts\\run_mvp_worker.py"),
        ),
    ]


# ---------------------------------------------------------------------------
# Stop processes — animated
# ---------------------------------------------------------------------------

def _stop_project_processes_animated(
    process_specs: list[ProcessSpec],
    psutil_module,
    console,
) -> list[StopResult]:
    from rich.progress import Progress, SpinnerColumn, TextColumn
    import time

    current_pid = os.getpid()
    results: list[StopResult] = []
    seen_pids: set[int] = set()
    targets: list[dict] = []

    # Collect from pid files
    for spec in process_specs:
        target = _load_pid_file_target(spec, psutil_module, current_pid)
        if target is None:
            continue
        targets.append(target)
        seen_pids.add(target["pid"])

    # Collect from process scan
    for process in psutil_module.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = int(process.info.get("pid") or 0)
        except Exception:
            pid = 0
        if pid in seen_pids or pid in {0, current_pid}:
            continue
        try:
            cmdline_list = process.info.get("cmdline") or []
        except Exception:
            cmdline_list = []
        if not _matches_project_process(cmdline_list, process_specs):
            continue
        targets.append({
            "pid": pid,
            "title": _detect_process_title(cmdline_list, process_specs),
            "source": "сканирование процессов",
            "cmdline": cmdline_list,
        })
        seen_pids.add(pid)

    if not targets:
        console.print("  [bold green]✔[/bold green] [green]Активных процессов проекта не найдено[/green]")
        return []

    for t in targets:
        pid = t["pid"]
        title = t["title"]
        source = t["source"]
        cmdline = t.get("cmdline") or t.get("spec", ProcessSpec("", "", "", [], Path(), Path(), ())).command

        # Spinner while terminating
        with Progress(
            SpinnerColumn(style="yellow"),
            TextColumn(f"[yellow]Останавливаю[/yellow] [bold]{title}[/bold] [dim](PID {pid})[/dim]"),
            console=console,
            transient=True,
        ) as prog:
            prog.add_task("", total=None)
            result = _terminate_process(pid, title, source, _format_command_preview(cmdline), psutil_module, current_pid)
            time.sleep(0.3)

        if result:
            results.append(result)
            _print_stop_result(console, result)
        else:
            console.print(f"  [dim]Пропущен PID {pid}[/dim]")

    return sorted(results, key=lambda r: (r.status != "stopped", r.title, r.pid))


def _print_stop_result(console, result: StopResult) -> None:
    status_map = {
        "stopped": ("[bold green]  STOPPED[/bold green]", "✔"),
        "killed":  ("[bold yellow]  KILLED [/bold yellow]", "⚡"),
        "gone":    ("[bold cyan]   GONE  [/bold cyan]", "👻"),
        "error":   ("[bold red]  ERROR  [/bold red]", "✘"),
    }
    label, icon = status_map.get(result.status, (f"[white]{result.status}[/white]", "?"))
    console.print(
        f"  {icon} {label}  [bold]{result.title}[/bold] "
        f"[dim](PID {result.pid} · {result.source})[/dim]"
    )


# ---------------------------------------------------------------------------
# Start processes — animated
# ---------------------------------------------------------------------------

def _stop_project_processes_quiet(
    process_specs: list[ProcessSpec],
    psutil_module,
) -> list[StopResult]:
    current_pid = os.getpid()
    results: list[StopResult] = []
    seen_pids: set[int] = set()
    targets: list[dict[str, Any]] = []

    for spec in process_specs:
        target = _load_pid_file_target(spec, psutil_module, current_pid)
        if target is None:
            continue
        targets.append(target)
        seen_pids.add(target["pid"])

    for process in psutil_module.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = int(process.info.get("pid") or 0)
        except Exception:
            pid = 0
        if pid in seen_pids or pid in {0, current_pid}:
            continue
        try:
            cmdline_list = process.info.get("cmdline") or []
        except Exception:
            cmdline_list = []
        if not _matches_project_process(cmdline_list, process_specs):
            continue
        targets.append(
            {
                "pid": pid,
                "title": _detect_process_title(cmdline_list, process_specs),
                "source": "Сканирование процессов",
                "cmdline": cmdline_list,
            }
        )
        seen_pids.add(pid)

    for target in targets:
        cmdline = target.get("cmdline") or target.get("spec", ProcessSpec("", "", "", [], Path(), Path(), ())).command
        result = _terminate_process(
            target["pid"],
            target["title"],
            target["source"],
            _format_command_preview(cmdline),
            psutil_module,
            current_pid,
        )
        if result is not None:
            results.append(result)

    return sorted(results, key=lambda r: (r.status != "stopped", r.title, r.pid))


def _start_processes_animated(
    process_specs: list[ProcessSpec],
    psutil_module,
    console,
) -> list[StartResult]:
    from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TimeElapsedColumn
    import time

    # On Windows, use pythonw.exe (no console) + CREATE_NO_WINDOW + STARTUPINFO(SW_HIDE)
    # This triple-layer approach ensures NO console window appears for child processes.
    creationflags = 0
    startupinfo = None
    child_python = str(VENV_PYTHON)
    if os.name == "nt":
        child_python = str(VENV_PYTHONW) if VENV_PYTHONW.exists() else str(VENV_PYTHON)
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0  # SW_HIDE

    results: list[StartResult] = []

    with Progress(
        SpinnerColumn(style="bright_green"),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=28, style="green", complete_style="bright_green"),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TimeElapsedColumn(),
        console=console,
    ) as prog:
        overall = prog.add_task("[bold white]Запуск сервисов...[/bold white]", total=len(process_specs))

        for spec in process_specs:
            svc_task = prog.add_task(
                f"{spec.icon} [cyan]{spec.title}[/cyan]",
                total=4,
            )

            # Step 1: prepare logs dir
            spec.log_file.parent.mkdir(parents=True, exist_ok=True)
            prog.advance(svc_task)
            time.sleep(0.12)

            # Step 2: launch process
            prog.update(svc_task, description=f"{spec.icon} [cyan]{spec.title}[/cyan] [dim]запускаю...[/dim]")
            with spec.log_file.open("a", encoding="utf-8") as log_stream:
                cmd = [child_python, *spec.command[1:]]
                process = subprocess.Popen(
                    cmd,
                    cwd=PROJECT_ROOT,
                    stdin=subprocess.DEVNULL,
                    stdout=log_stream,
                    stderr=subprocess.STDOUT,
                    creationflags=creationflags,
                    startupinfo=startupinfo,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
                )
            prog.advance(svc_task)
            time.sleep(0.15)

            # Step 3: write pid
            spec.pid_file.write_text(
                json.dumps({"pid": process.pid, "name": spec.key}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            prog.advance(svc_task)
            time.sleep(0.12)

            # Step 4: probe alive
            prog.update(svc_task, description=f"{spec.icon} [cyan]{spec.title}[/cyan] [dim]проверяю...[/dim]")
            time.sleep(1.0)
            alive = process.poll() is None
            status = "running" if alive else "failed"
            prog.advance(svc_task)

            results.append(StartResult(spec=spec, pid=process.pid, alive=alive, status=status))

            if alive:
                prog.update(svc_task, description=f"{spec.icon} [bright_green]{spec.title}[/bright_green] [green]● running[/green]")
            else:
                prog.update(svc_task, description=f"{spec.icon} [red]{spec.title}[/red] [bold red]✘ failed[/bold red]")

            prog.advance(overall)

    return results


# ---------------------------------------------------------------------------
# Final summary
# ---------------------------------------------------------------------------

def _start_processes_quiet(
    process_specs: list[ProcessSpec],
    psutil_module,
) -> list[StartResult]:
    creationflags = 0
    startupinfo = None
    child_python = str(VENV_PYTHON)
    if os.name == "nt":
        child_python = str(VENV_PYTHONW) if VENV_PYTHONW.exists() else str(VENV_PYTHON)
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0

    results: list[StartResult] = []
    for spec in process_specs:
        spec.log_file.parent.mkdir(parents=True, exist_ok=True)
        with spec.log_file.open("a", encoding="utf-8") as log_stream:
            cmd = [child_python, *spec.command[1:]]
            process = subprocess.Popen(
                cmd,
                cwd=PROJECT_ROOT,
                stdin=subprocess.DEVNULL,
                stdout=log_stream,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
                startupinfo=startupinfo,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
            )

        spec.pid_file.write_text(
            json.dumps({"pid": process.pid, "name": spec.key}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        time.sleep(1.0)
        alive = process.poll() is None
        status = "running" if alive else "failed"
        results.append(StartResult(spec=spec, pid=process.pid, alive=alive, status=status))

    return results


def _render_final_summary(
    console,
    diagnostics: list[tuple[str, str, str]],
    stop_results: list[StopResult],
    start_results: list[StartResult],
) -> None:
    from rich.table import Table
    from rich.panel import Panel

    # Service table
    table = Table(
        show_header=True,
        header_style="bold white",
        border_style="bright_blue",
        show_edge=True,
        padding=(0, 1),
    )
    table.add_column("Иконка", no_wrap=True, min_width=3)
    table.add_column("Сервис", style="bold cyan", no_wrap=True)
    table.add_column("PID", style="white", no_wrap=True, min_width=7)
    table.add_column("Статус", no_wrap=True, min_width=14)
    table.add_column("Лог", style="dim white")

    all_ok = True
    for item in start_results:
        if item.alive:
            status_cell = "[bold bright_green]● running[/bold bright_green]"
        else:
            status_cell = "[bold red]✘ failed[/bold red]"
            all_ok = False
        table.add_row(
            item.spec.icon,
            item.spec.title,
            str(item.pid),
            status_cell,
            str(item.spec.log_file),
        )
    console.print(table)
    console.print()

    # Warnings
    warnings = [label for label, _, status in diagnostics if status in ("warn", "error")]

    if not all_ok:
        msg = (
            "[bold red]✘  Не все сервисы запустились![/bold red]\n"
            f"[white]Проверьте логи в [dim]{LOGS_DIR}[/dim] и конфигурацию .env[/white]"
        )
        border = "red"
    elif warnings:
        msg = (
            "[bold yellow]⚠  Проект запущен с предупреждениями[/bold yellow]\n"
            f"[white]Проблемы: [yellow]{', '.join(warnings)}[/yellow][/white]"
        )
        border = "yellow"
    else:
        stopped_count = len(stop_results)
        stopped_note = f" • остановлено старых: {stopped_count}" if stopped_count else ""
        msg = (
            "[bold bright_green]✔  Проект запущен успешно![/bold bright_green]\n"
            f"[white]Сервисы работают в фоне{stopped_note}.[/white]\n"
            f"[dim]Логи: {LOGS_DIR}[/dim]"
        )
        border = "bright_green"

    console.print(Panel.fit(msg, border_style=border, padding=(0, 2)))


# ---------------------------------------------------------------------------
# Process management helpers
# ---------------------------------------------------------------------------

def _matches_project_process(cmdline_list: list[str], process_specs: list[ProcessSpec]) -> bool:
    if not cmdline_list:
        return False
    commandline = _normalize_commandline(cmdline_list)
    project_root = str(PROJECT_ROOT).replace("\\", "/").lower()
    if project_root not in commandline:
        return False
    return any(marker.lower().replace("\\", "/") in commandline for spec in process_specs for marker in spec.markers)


def _matches_process_spec(cmdline_list: list[str], spec: ProcessSpec) -> bool:
    if not cmdline_list:
        return False
    commandline = _normalize_commandline(cmdline_list)
    project_root = str(PROJECT_ROOT).replace("\\", "/").lower()
    if project_root not in commandline:
        return False
    return any(marker.lower().replace("\\", "/") in commandline for marker in spec.markers)


def _detect_process_title(cmdline_list: list[str], process_specs: list[ProcessSpec]) -> str:
    commandline = _normalize_commandline(cmdline_list)
    for spec in process_specs:
        for marker in spec.markers:
            if marker.lower().replace("\\", "/") in commandline:
                return spec.title
    return "Project process"


def _normalize_commandline(cmdline_list: list[str]) -> str:
    return " ".join(cmdline_list).replace("\\", "/").lower()


def _format_command_preview(cmdline_list: list[str]) -> str:
    if isinstance(cmdline_list, list):
        preview = " ".join(str(c) for c in cmdline_list).strip()
    else:
        preview = str(cmdline_list)
    if not preview:
        return "(empty)"
    if len(preview) <= MAX_COMMAND_PREVIEW_LENGTH:
        return preview
    return preview[: MAX_COMMAND_PREVIEW_LENGTH - 3] + "..."


def _load_pid_file_target(spec: ProcessSpec, psutil_module, current_pid: int) -> dict[str, Any] | None:
    payload = _load_json_file(spec.pid_file)
    spec.pid_file.unlink(missing_ok=True)

    try:
        pid = int(payload.get("pid") or 0)
    except (TypeError, ValueError):
        return None

    if pid in {0, current_pid}:
        return None

    cmdline_list = _read_process_cmdline(pid, psutil_module)
    if not _matches_process_spec(cmdline_list, spec):
        return None

    return {
        "pid": pid,
        "title": spec.title,
        "source": f"pid-file:{spec.pid_file.name}",
        "spec": spec,
        "cmdline": cmdline_list,
    }


def _read_process_cmdline(pid: int, psutil_module) -> list[str]:
    try:
        process = psutil_module.Process(pid)
    except Exception:
        return []

    try:
        cmdline = process.cmdline() or []
    except Exception:
        return []

    return [str(part) for part in cmdline]


def _terminate_process(
    pid: int,
    title: str,
    source: str,
    command_preview: str,
    psutil_module,
    current_pid: int,
) -> StopResult | None:
    if pid in {0, current_pid}:
        return None
    try:
        process = psutil_module.Process(pid)
    except psutil_module.NoSuchProcess:
        return StopResult(pid=pid, title=title, source=source, status="gone", command_preview=command_preview)
    except Exception:
        return StopResult(pid=pid, title=title, source=source, status="error", command_preview=command_preview)

    try:
        children = process.children(recursive=True)
    except Exception:
        children = []

    try:
        process.terminate()
        try:
            process.wait(timeout=8)
            status = "stopped"
        except psutil_module.TimeoutExpired:
            for child in children:
                try:
                    child.kill()
                except Exception:
                    pass
            process.kill()
            process.wait(timeout=5)
            status = "killed"
    except psutil_module.NoSuchProcess:
        status = "gone"
    except Exception:
        status = "error"

    return StopResult(pid=pid, title=title, source=source, status=status, command_preview=command_preview)


# ---------------------------------------------------------------------------
# Manifest & utilities
# ---------------------------------------------------------------------------

def _write_runtime_manifest(process_specs: list[ProcessSpec]) -> None:
    MANIFEST_FILE.write_text(
        json.dumps(
            {
                "project_root": str(PROJECT_ROOT),
                "requirements_sha256": _file_sha256(REQUIREMENTS_FILE),
                "processes": [spec.key for spec in process_specs],
                "updated_at": int(time.time()),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def _ensure_runtime_dirs() -> None:
    PROJECT_ROOT.mkdir(parents=True, exist_ok=True)
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


if __name__ == "__main__":
    raise SystemExit(main())
