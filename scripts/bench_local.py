"""离线性能与内存基准：模拟 20 段真实英文文章调用 /api/analyze/local。

用法（Windows PowerShell）：
    conda activate bifrost
    python scripts/bench_local.py

默认优先连接正在运行的本机后端（http://127.0.0.1:18420，并读取 data/bifrost.pid 报告其 RSS）；
若后端未启动，则自动回退到进程内 TestClient（临时数据目录 + 硬链接真实离线词典）跑同一接口。
"""
from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 20 段贴近 Hacker News / Reddit 风格的真实英文技术社区段落
SAMPLE_TEXTS: list[str] = [
    "We tried to shoehorn a legacy ORM into this microservice, and it quickly turned into a maintenance footgun. Honestly, the abstraction is too leaky to justify all the boilerplate.",
    "The vendor shipped a firmware update that bricked half the fleet overnight. Their postmortem was remarkably candid about how a single race condition slipped through staging.",
    "Hot take: most microservices architectures are distributed monoliths with extra YAML. You pay the network latency tax without gaining any real autonomy between teams.",
    "I spent the entire weekend debugging a flaky integration test, only to discover the fixture was mutating a shared global dictionary between cases. Classic footgun.",
    "Her benchmark numbers were suspiciously optimistic until she realized her cache layer was returning stale entries for every single query during the warmup phase.",
    "The compiler team quietly dropped support for that legacy flag, which blindsided downstream maintainers who had hardcoded it into their release pipelines.",
    "His talk on incremental type checking was refreshingly pragmatic; he argued that gradual adoption beats a big-bang rewrite almost every single time.",
    "That startup pivoted three times in eighteen months and somehow landed on a profitable niche selling compliance tooling to regional banks.",
    "The pull request looked tiny on the surface, but the reviewer spotted a subtle off-by-one error that would have silently corrupted every paginated response.",
    "I'm not convinced that rewriting the frontend in a brand new framework counts as progress when the existing bundle already loads in under a second.",
    "Their incident response plan had a glaring gap: nobody had actually tested restoring the database snapshot before the outage hit.",
    "The documentation claims the endpoint is idempotent, yet retrying a failed request occasionally creates duplicate invoices. That's a recipe for painful reconciliation.",
    "She pushed back on the proposed deadline, warning that the migration scripts were untested and the rollback path existed only in someone's head.",
    "An unusually honest retrospective revealed that the outage stemmed from an undocumented manual step in the deployment runbook.",
    "Local-first software is having a moment again; users are tired of losing access to their own notes whenever a subscription lapses or a server goes dark.",
    "The new profiler surfaced an unexpected hotspot in the serialization layer, where repeated allocations were quietly eating half of the available CPU budget.",
    "He was skeptical of the rewrite until the maintainers showed him a reproducible benchmark rather than a vague promise of cleaner architecture.",
    "The alert fired at 3 a.m. because a background job had exhausted the connection pool; the fix took five minutes, the follow-up discussion took two weeks.",
    "Reading the changelog carefully saved me from a nasty surprise: the default timeout changed from thirty seconds to eight, which broke our batch importer.",
    "Their design doc was unusually thorough about failure modes, including what happens when the upstream service rate-limits requests during a traffic spike.",
]


def _rss_mb(pid: int) -> float:
    """读取指定进程常驻内存（WorkingSetSize，单位 MB）；失败返回 -1。"""
    if sys.platform != "win32":
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0

    from ctypes import wintypes

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]

    handle = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED | VM_READ
    if not handle:
        return -1.0
    try:
        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return -1.0
        return counters.WorkingSetSize / (1024.0 * 1024.0)
    finally:
        kernel32.CloseHandle(handle)


def _build_items() -> list[dict[str, str]]:
    return [{"id": str(i), "text": text} for i, text in enumerate(SAMPLE_TEXTS)]


def _server_alive(base_url: str) -> bool:
    try:
        import httpx

        resp = httpx.get(f"{base_url.rstrip('/')}/api/health", timeout=1.5, trust_env=False)
        return resp.status_code == 200
    except Exception:
        return False


def _measure(client: Any, items: list[dict[str, str]], difficulties: list[str], iterations: int) -> dict[str, dict[str, Any]]:
    """通过 TestClient/httpx 客户端重复请求 /api/analyze/local 并统计耗时。"""
    report: dict[str, dict[str, Any]] = {}
    for diff in difficulties:
        payload = {"lang": "en", "difficulty": diff, "items": items}
        warm = client.post("/api/analyze/local", json=payload)
        warm.raise_for_status()
        word_count = sum(len(r.get("words", [])) for r in warm.json().get("results", []))
        times: list[float] = []
        for _ in range(iterations):
            t0 = time.perf_counter()
            resp = client.post("/api/analyze/local", json=payload)
            resp.raise_for_status()
            times.append((time.perf_counter() - t0) * 1000.0)
        ordered = sorted(times)
        p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
        report[diff] = {
            "avg_ms": statistics.mean(times),
            "p95_ms": p95,
            "max_ms": max(times),
            "words": word_count,
        }
    return report


def _run_http(base_url: str, items: list[dict[str, str]], difficulties: list[str], iterations: int) -> tuple[dict[str, dict[str, Any]], float]:
    import httpx

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=15.0, trust_env=False) as client:
        report = _measure(client, items, difficulties, iterations)

    pid_file = PROJECT_ROOT / "data" / "bifrost.pid"
    rss = -1.0
    if pid_file.exists():
        try:
            rss = _rss_mb(int(pid_file.read_text(encoding="utf-8").strip()))
        except (ValueError, OSError):
            rss = -1.0
    return report, rss


def _run_inprocess(items: list[dict[str, str]], difficulties: list[str], iterations: int) -> tuple[dict[str, dict[str, Any]], float]:
    tmp_dir = Path(tempfile.mkdtemp(prefix="bifrost-bench-"))
    prev_data_dir = os.environ.get("BIFROST_DATA_DIR")
    try:
        for name in ("dictionary_release.db", "ecdict.db"):
            src = PROJECT_ROOT / "data" / name
            if src.exists():
                dst = tmp_dir / name
                try:
                    os.link(src, dst)  # 硬链接复用真实词典，避免大文件拷贝
                except OSError:
                    shutil.copy2(src, dst)
                break
        os.environ["BIFROST_DATA_DIR"] = str(tmp_dir)
        from bifrost.config import reset_config

        reset_config()
        from fastapi.testclient import TestClient

        from bifrost.main import create_app

        with TestClient(create_app()) as client:
            report = _measure(client, items, difficulties, iterations)
        return report, _rss_mb(os.getpid())
    finally:
        if prev_data_dir is None:
            os.environ.pop("BIFROST_DATA_DIR", None)
        else:
            os.environ["BIFROST_DATA_DIR"] = prev_data_dir
        from bifrost.config import reset_config

        reset_config()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bifrost /api/analyze/local 离线基准（20 段英文）")
    parser.add_argument("--base-url", default="http://127.0.0.1:18420", help="本机后端地址")
    parser.add_argument("--iterations", type=int, default=8, help="每个难度档位的计时轮数")
    parser.add_argument("--difficulty", nargs="+", default=["L0", "L2"], help="要测的难度档位")
    parser.add_argument("--inprocess", action="store_true", help="强制使用进程内 TestClient")
    args = parser.parse_args()

    items = _build_items()
    if not args.inprocess and _server_alive(args.base_url):
        report, rss = _run_http(args.base_url, items, args.difficulty, args.iterations)
        mode = f"HTTP {args.base_url}（本机后端进程）"
    else:
        report, rss = _run_inprocess(items, args.difficulty, args.iterations)
        mode = "进程内 TestClient（临时数据目录 + 真实离线词典硬链接）"

    print("Bifrost 本地分析基准：20 段英文，单批调用 /api/analyze/local")
    print(f"运行方式：{mode}")
    print(f"计时轮数：{args.iterations}（已预热 1 轮）")
    print("-" * 64)
    all_pass = True
    for diff in args.difficulty:
        stats = report[diff]
        ok = stats["avg_ms"] < 50.0
        all_pass = all_pass and ok
        print(
            f"{diff}: 平均 {stats['avg_ms']:.2f} ms | P95 {stats['p95_ms']:.2f} ms | "
            f"最大 {stats['max_ms']:.2f} ms | 标注词数 {stats['words']} | "
            f"目标<50ms {'PASS' if ok else 'FAIL'}"
        )
    print("-" * 64)
    if rss >= 0:
        print(f"进程常驻内存 RSS：{rss:.1f} MB")
    else:
        print("进程常驻内存 RSS：未能读取（HTTP 模式需存在 data/bifrost.pid）")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
