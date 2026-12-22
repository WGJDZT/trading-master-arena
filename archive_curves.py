"""独立运行的资金曲线归档任务。只读个体账本，按北京时间导出，保留七个工作日。"""
from __future__ import annotations

import argparse
import logging
import os
import tempfile
from datetime import date
from pathlib import Path

from arena import clock, replays


def publish(data, wide=False):
    from arena.replay_video import encode
    from arena import replay_race
    day = date.fromisoformat(data["day"])
    prev = replay_race.previous(day)
    if prev and prev["end"] == replays.CLOSE:
        prior = {r["id"]: r["rank"] for r in replay_race.rank(prev, replays.CLOSE)}
        if len(prior) == len(prev["series"]) and set(prior) == {s["id"] for s in data["series"]}:
            data = dict(data, prior=prior)
    out = replays.path_for(day, wide)
    if out.exists() and not replays.is_generated(day, wide):
        raise FileExistsError(f"不覆盖未登记的同名文件 {out}")
    if replays.video_end(day, wide) > data["end"]:
        raise ValueError("已有更完整的视频")
    # 在同一文件系统写临时文件。失败时保留上一次可用的视频和分钟表。
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        path = Path(tmp) / "render.mp4"
        if wide:
            encode(data, path, wide=True)
        else:
            encode(data, path)
        with path.open("rb") as stream:
            if path.stat().st_size < 1024 or stream.read(8)[4:] != b"ftyp":
                raise ValueError("视频文件不完整")
        if out.exists() and not replays.is_generated(day, wide):
            raise FileExistsError(out)
        if replays.video_end(day, wide) > data["end"]:
            raise ValueError("已有更完整的视频")
        # 旧版通过文件标识核验，硬链接能在登记失败时恢复同一个文件。
        prior = Path(tmp) / "previous.mp4"
        if out.exists():
            prior.hardlink_to(out)
        path.replace(out)
        try:
            if wide:
                replays.mark_generated(day, data["end"], True)
            else:
                replays.mark_generated(day, data["end"])
        except Exception:
            if prior.exists():
                prior.replace(out)
            else:
                out.unlink(missing_ok=True)
            raise
    logging.info("已生成 %s end=%s bytes=%d", out.name, data["end"], out.stat().st_size)


def run(today: date, *, preview=False, render=None, tables_only=False, dual=False):
    from arena import replay_data, replay_race
    keep = replays.workdays(today)
    replays.OUTPUT.mkdir(parents=True, exist_ok=True)
    if render:
        if render not in keep:
            raise ValueError("仅能重绘近 7 个工作日")
        saved = replay_data.load(render)
        if saved is None:
            raise ValueError("该日期尚无分钟表")
        publish(saved)
        if dual:
            publish(saved, wide=True)
        return
    failures = []
    for day in keep:
        try:
            if day == today and not preview and clock.minute(clock.clock()) < 905:
                continue
            saved = replay_data.load(day)
            if not saved or saved["end"] < replays.CLOSE:
                data = replays.load_day(day)
                if data and (not saved or data["end"] >= saved["end"]):
                    replay_data.save(data)
                    saved = replay_data.load(day)
                    logging.info("已保存 %s 截至 %d 分钟的 %d 个体权益", day, data["end"], len(data["series"]))
            if saved and dual and not clock.session(clock.minute(clock.clock())):
                try:
                    replay_race.prepare(saved)
                except Exception:
                    failures.append(day.isoformat())
                    logging.exception("归档完整交易失败 %s", day)
            if saved and not tables_only:
                for wide in ((False, True) if dual else (False,)):
                    if replays.video_end(day, wide) < saved["end"]:
                        try:
                            publish(saved, wide=wide)
                        except Exception:
                            failures.append(day.isoformat())
                            logging.exception("归档视频失败 %s wide=%s", day, wide)
        except Exception:
            failures.append(day.isoformat())
            logging.exception("归档失败 %s", day)
    replays.prune(today)
    replay_data.prune(today)
    if failures:
        raise RuntimeError("归档未完成 " + ", ".join(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--preview", action="store_true", help="同时制作今日盘中版")
    group.add_argument("--render", type=date.fromisoformat, help="只用已归档的数据表重新制作指定日期")
    group.add_argument("--tables-only", action="store_true", help="仅保留分钟数据")
    args = parser.parse_args()
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
    logging.basicConfig(filename=replays.config.DATA / "curve-archive.log", encoding="utf8",
                        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    now = clock.clock()
    # 延迟的计划任务若落在开盘时段，仅保存表格。手动请求的预览、重绘由操作者决定。
    skip_video = not (args.preview or args.render) and bool(clock.session(clock.minute(now)))
    try:
        run(now.date(), preview=args.preview, render=args.render,
            tables_only=args.tables_only or skip_video, dual=True)
    except Exception:
        logging.exception("资金曲线归档失败")
        raise


if __name__ == "__main__":
    main()
