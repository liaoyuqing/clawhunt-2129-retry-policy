"""生成交付证据：真实 pytest 输出 + 机读验收状态表。

用法（在仓库根目录）：
    python scripts/collect_evidence.py

输出：
    docs/checks/pytest-output.txt    真实测试输出（含退出码）
    docs/checks/ac-states.log        验收标准 / 状态项 / 期望值 / 实测值 / 证据文件
    docs/checks/demo-scenarios.log   四场景演示的真实输出（可注入时钟，无真实等待）
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "docs" / "checks"

AC_CASES = [
    (
        "1. 上游 mock 依次返回 503、503、200 时调用成功且日志中 attempt_no 为 1、2、3",
        "tests/test_acceptance_criteria.py::test_ac1_503_503_200_succeeds_with_attempt_no_1_2_3",
    ),
    (
        "2. 上游返回 400 时只调用 1 次",
        "tests/test_acceptance_criteria.py::test_ac2_400_is_called_only_once",
    ),
    (
        "3. 429 携带 Retry-After 为 3 秒时，下一次尝试的等待时长不少于 3 秒",
        "tests/test_acceptance_criteria.py::test_ac3_429_retry_after_3_waits_at_least_3_seconds",
    ),
    (
        "4. 剩余时限不足 1 秒时不再重试并返回 504 UPSTREAM_TIMEOUT",
        "tests/test_acceptance_criteria.py::test_ac4_less_than_one_second_left_returns_504_without_new_call",
    ),
]

EXPECTED = [
    "调用成功且 attempt_no 序列为 1/2/3",
    "上游调用次数为 1",
    "等待时长不少于 3 秒",
    "返回 504 UPSTREAM_TIMEOUT 且不再调用上游",
]


def run_pytest() -> tuple[int, str]:
    """跑一遍完整测试套件，返回退出码与输出文本。"""
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-v", "--no-header", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = (completed.stdout or "") + (completed.stderr or "")
    return completed.returncode, output


def count_cases(output: str) -> int:
    """从 pytest 输出里数出 PASSED 的用例数。"""
    return len(re.findall(r"\bPASSED\b", output))


def run_demo() -> tuple[int, str]:
    """跑一遍四场景演示脚本，返回退出码与输出文本。"""
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "demo_scenarios.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    code, output = run_pytest()
    passed = count_cases(output)

    header = [
        "# 真实测试输出",
        "",
        "命令：python -m pytest -v --no-header -p no:cacheprovider",
        f"退出码：{code}",
        f"通过用例数：{passed}",
        "",
        "```text",
    ]
    body = output.rstrip().splitlines()
    footer = ["```", ""]
    (CHECKS / "pytest-output.txt").write_text(
        "\n".join(header + body + footer), encoding="utf-8"
    )

    lines = [
        "# 验收标准机读状态表",
        "# 字段：AC | 状态项 | 期望值 | 实测值 | 证据文件",
    ]
    for index, (ac, case) in enumerate(AC_CASES, start=1):
        matched = re.search(
            re.escape(case.split("::")[-1]) + r".{0,400}?(PASSED|FAILED)", output
        )
        status = matched.group(1) if matched else "UNKNOWN"
        lines.append(
            f"AC{index} | 用例通过 | {EXPECTED[index - 1]} | {status} | {case} |"
        )
    lines.append(f"ALL | 完整套件退出码 | 0 | {code} | docs/checks/pytest-output.txt |")
    lines.append(f"ALL | 通过用例数 | 大于等于 4 | {passed} | docs/checks/pytest-output.txt |")
    (CHECKS / "ac-states.log").write_text("\n".join(lines) + "\n", encoding="utf-8")

    demo_code, demo_output = run_demo()
    (CHECKS / "demo-scenarios.log").write_text(
        "# 四场景演示真实输出\n"
        f"# 命令：python scripts/demo_scenarios.py\n"
        f"# 退出码：{demo_code}\n\n"
        "\"\"\"text\n" + demo_output.rstrip() + "\n\"\"\"\n",
        encoding="utf-8",
    )

    print(f"pytest 退出码 {code}，通过用例数 {passed}")
    print(f"四场景演示退出码 {demo_code}")
    print("证据已写入 " + str(CHECKS))
    return code if demo_code == 0 else demo_code


if __name__ == "__main__":
    raise SystemExit(main())
