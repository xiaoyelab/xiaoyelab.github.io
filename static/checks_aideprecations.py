"""checks_aideprecations.py — AI Deprecations 公开数据面的可重跑检查。

    # 三个文件放在同一目录（silent.py / library.py / 本文件）：
    python3 silent.py run checks_aideprecations.py

四条（2026-11-06 实测：三条红、一条绿）：
  1. counts-reconcile      每个 source 声明的 rows 必须等于 data.json 里该 provider 的实际行数
  2. unread-sources-visible 「从没读到过」的 source 必须有可消费的表达（unread_sources 或 unknown 占位行）
  3. provider-unique       sources 里一个 provider 只能有一条（否则状态自相矛盾）
  4. carried-rows-honest   携带行必须标 not_verified，且 last_checked 早于 generated（不能伪装当天）

绿的这条（4）要保留：它是这个 feed 目前做得最对的地方。
"""

import json
import os
import subprocess
import sys
import time

# 2026-11-07：原来这里写的是 /Users/0130yy/... 的绝对路径——那是我机器的目录。
# 陌生人下载后这个 insert 指向一个不存在的路径，紧跟着 import 就崩。
# 现在指向本文件所在目录：三个文件放一起就能跑。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from silent import check, UNKNOWN  # noqa: E402
from library import counts_add_up, key_unique  # noqa: E402

URL = "https://aideprecations.neocities.org/data.json"
PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")


def _load():
    """先直连，不通再用环境里的 HTTPS_PROXY。SSL 偶发 EOF（rc=35），各试两次再判「看不见」。

    2026-11-07 改：原来写死 `-x http://127.0.0.1:7890`，那是我的机器。陌生人下载下来只会
    拿到四个 unknown（或者以为这个 feed 坏了）——检查器不该带着作者的本地配置出门。"""
    last = None
    tries = [None] + ([PROXY] if PROXY else [])
    for proxy in tries:
        for _ in range(2):
            cmd = ["curl", "-sS", "-m", "40"] + (["-x", proxy] if proxy else []) + [URL]
            p = subprocess.run(cmd, capture_output=True, text=True)
            if p.returncode == 0 and p.stdout.strip():
                try:
                    return json.loads(p.stdout), None
                except json.JSONDecodeError as e:
                    last = f"data.json 不是 JSON：{e}"
                    break
            last = f"curl rc={p.returncode} {p.stderr.strip()[:80]}"
            time.sleep(1)
    return None, f"拉不到 data.json（{last}）"


@check("counts-reconcile", "每个 source 的 rows 应等于该 provider 的实际行数。保护：判断 provider 覆盖量时，不用在两个互相矛盾的计数里挑一个信")
def _counts():
    d, err = _load()
    if err:
        return UNKNOWN, err
    actual = {}
    for m in d.get("models") or []:
        actual[m.get("provider")] = actual.get(m.get("provider"), 0) + 1
    declared = {s.get("provider"): s.get("rows") for s in (d.get("sources") or [])
                if s.get("rows") is not None}
    return counts_add_up(declared, actual)


@check("unread-sources-visible", "从没读到的 source 必须有 unread_sources 或 unknown 占位行。保护：决定『这个 provider 没有过时模型』还是『我们从来没读到它』——两者不能同形")
def _unread():
    d, err = _load()
    if err:
        return UNKNOWN, err
    unread = [s for s in (d.get("sources") or [])
              if s.get("last_success") is None and not (s.get("rows") or 0)]
    if not unread:
        return True, "没有「从未读到」的 source"
    has_array = bool(d.get("unread_sources"))
    placeholders = [m for m in (d.get("models") or [])
                    if str(m.get("check_status")) == "unknown"]
    if has_array or placeholders:
        return True, f"{len(unread)} 个未读 source 有可消费的表达（unread_sources={has_array}, 占位行={len(placeholders)}）"
    names = ", ".join(sorted({s.get("provider") or "?" for s in unread}))
    return False, f"{len(unread)} 个 source 从未读成功（{names}），但 data.json 没有 unread_sources / unknown 行"


@check("provider-unique", "sources 里同一 provider 只能出现一次。保护：按 provider 聚合的消费者不会同时拿到两条相反的状态")
def _unique():
    d, err = _load()
    if err:
        return UNKNOWN, err
    srcs = d.get("sources") or []
    return key_unique([{"provider": s.get("provider")} for s in srcs], "provider")


@check("carried-rows-honest", "携带行必须标 not_verified，且 last_checked 早于 generated。保护：决定某行是不是今天验证过的——携带行不能冒充当天")
def _carried():
    d, err = _load()
    if err:
        return UNKNOWN, err
    gen = d.get("generated") or ""
    bad = []
    for m in d.get("models") or []:
        lc = m.get("last_checked") or ""
        if lc and gen and lc > gen:
            bad.append(f"{m.get('model_id')} last_checked 晚于 generated")
    carried = [m for m in (d.get("models") or []) if str(m.get("check_status")) == "not_verified"]
    for m in carried:
        if not (m.get("last_checked") or "") < gen:
            bad.append(f"{m.get('model_id')} 标了 not_verified 但 last_checked 不早于 generated")
    return (not bad), (f"{len(bad)} 条不自洽" if bad else f"{len(carried)} 条携带行都带旧的 last_checked")
