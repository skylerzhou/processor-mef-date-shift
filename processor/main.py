"""processor-mef-date-shift: move every date in a MEF 2 file.

For every .mef file the data-source staged into INPUT_DIR (a run is meant to be
given one), writes a copy to

    OUTPUT_DIR/sub-<subject>[_ses-<session>]_task-<task>_recording-<rate>Hz_ieeg-mef/<the file's name>

with every time in it moved by the same whole number of days, so the recording
starts on START_DATE (2000-01-01 unless set) at the same time of day. The times
are in three places and all are moved: the header's start and end time, the
start of every data block, and every entry of the block index. <rate> is the
sampling frequency in the file's header.

A copy reaches OUTPUT_DIR only after it has been read back against the staged
file: nothing differs but those times and their checksums, and no time of the
original recording is left. Every run ends with the copies in OUTPUT_DIR or
with exit code 1 and a one-line reason. See README.md for the parameters.
"""

from __future__ import annotations

import datetime
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from processor import mef_file, mef_header

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", stream=sys.stdout, force=True)
log = logging.getLogger("mef-date-shift")

AUTO = "auto"
LABEL = re.compile(r"[A-Za-z0-9]+")


class ShiftError(RuntimeError):
    """A failure with a message meant for the person who started the run."""


@dataclass
class Config:
    """The run's settings, from environment variables. "auto" is every optional one's default: an empty
    default would make the parameter look required in the run form."""
    input_dir: str = "/data/input"
    output_dir: str = "/data/output"
    start_date: str = "2000-01-01"     # the date (UTC) the recording starts on after the shift
    offset_days: str = AUTO            # a whole number of days to shift by, or "auto": whatever reaches start_date
    subject: str = AUTO                # the subject label for the output folder, or "auto": read from the staged path
    session: str = AUTO                # the session label, or "auto": read from the staged path, left out if not there
    task: str = "clinical"

    @classmethod
    def from_env(cls) -> "Config":
        def get(name: str, default: str) -> str:
            return (os.getenv(name) or "").strip() or default
        return cls(get("INPUT_DIR", cls.input_dir), get("OUTPUT_DIR", cls.output_dir), get("START_DATE", cls.start_date),
                   get("OFFSET_DAYS", cls.offset_days), get("SUBJECT", cls.subject), get("SESSION", cls.session),
                   get("TASK", cls.task))


# --- the output folder's name -------------------------------------------------------------------------

def _label(value: str, prefix: str, what: str) -> str:
    """A BIDS label from a parameter: "sub-01" and "01" both give "01"."""
    label = value[len(prefix):] if value.startswith(prefix) else value
    if not LABEL.fullmatch(label):
        raise ShiftError(f"{what} has to be letters and digits only, got {value!r}")
    return label


def _from_path(path: str, prefix: str) -> str:
    """The <label> of a <prefix><label> in the names along a path: "" when there is none.

    It has to be a whole part of a name: at its start or after "_", and ending at "_", ".", "/" or the end.
    """
    found = list(dict.fromkeys(re.findall(rf"(?:^|[/_]){prefix}([A-Za-z0-9]+)(?=[/_.]|$)", path)))
    if len(found) > 1:
        raise ShiftError(f"the staged path names more than one {prefix}: {', '.join(found)}")
    return found[0] if found else ""


def folder_name(config: Config, staged_path: str, hz: float) -> str:
    """sub-<subject>[_ses-<session>]_task-<task>_recording-<rate>Hz_ieeg-mef for one file.

    `staged_path` is the file's path inside INPUT_DIR. The subject and the session are the
    parameters when they are set, and are read from that path otherwise.
    """
    if config.subject.lower() == AUTO:
        subject = _from_path(staged_path, "sub-")
        if not subject:
            raise ShiftError(f"the staged path ({staged_path}) does not name a subject (sub-<label>), so the output "
                             "folder can't be named. Set the SUBJECT parameter")
    else:
        subject = _label(config.subject, "sub-", "SUBJECT")
    if config.session.lower() == AUTO:
        session = _from_path(staged_path, "ses-")
    else:
        session = _label(config.session, "ses-", "SESSION")
    task = _label(config.task, "task-", "TASK")
    parts = [f"sub-{subject}"] + ([f"ses-{session}"] if session else [])
    return "_".join(parts + [f"task-{task}", f"recording-{mef_header.frequency_label(hz)}"]) + "_ieeg-mef"


# --- one file -----------------------------------------------------------------------------------------

def offset_days(config: Config, header: bytes) -> int:
    """How many days this file moves by."""
    if config.offset_days.lower() != AUTO:
        if not re.fullmatch(r"[+-]?\d+", config.offset_days):
            raise ShiftError(f"OFFSET_DAYS has to be a whole number of days or \"auto\", got {config.offset_days!r}")
        days = int(config.offset_days)
        if days == 0:
            raise ShiftError("OFFSET_DAYS is 0, which would leave the real dates")
        return days
    try:
        date = datetime.date.fromisoformat(config.start_date)
    except ValueError as e:
        raise ShiftError(f"START_DATE has to be a date like 2000-01-01, got {config.start_date!r}") from e
    days = mef_header.days_to(header, date)
    if days == 0:
        raise ShiftError(f"its header already starts on {config.start_date}: it looks shifted already")
    return days


def shift_file(source: Path, staged_path: str, config: Config, output_dir: Path) -> Path:
    """Write the copy of one file with every time in it shifted, and check it. Returns the copy. Raises ShiftError or MefError."""
    size = source.stat().st_size
    with source.open("rb") as f:
        header = f.read(mef_header.HEADER_LENGTH)
        mef_header.check(header)
        mef_file.check(f, header)           # before anything is written: can all its times be shifted correctly?
    hz = mef_header.sampling_frequency(header)
    days = offset_days(config, header)
    new_header = mef_header.shifted(header, days)

    target = output_dir / folder_name(config, staged_path, hz) / source.name
    if target.exists():
        raise ShiftError(f"two staged files would be written to {target.relative_to(output_dir)}")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Written under another name, checked, and only then given its own: the target is either not
    # there or a copy that passed. The times are shifted as they are written, so no real date is
    # at any moment in OUTPUT_DIR.
    part = target.with_name(target.name + ".part")
    try:
        with source.open("rb") as recording, part.open("wb") as copy:
            copy.write(new_header)
            blocks = mef_file.shift_rest(recording, copy, header, days)
        with source.open("rb") as recording, part.open("rb") as copy:
            checked = mef_file.verify(recording, copy, header, days)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)

    # The offset is logged because files of one recording have to move by the same one (see README).
    # With the shifted date it gives the real date, so a run's log is as private as the recording.
    log.info("  %g Hz, moved by %+d days: its header, %d blocks and %d index entries", hz, days, blocks, blocks)
    log.info("  its header now says %s to %s UTC", mef_header.as_utc(mef_header.start_time(new_header)),
             mef_header.as_utc(mef_header.end_time(new_header)) if mef_header.end_time(new_header) > 0 else "(no end time)")
    log.info("  checked against the staged file: nothing differs but those times and their checksums, and no time "
             "of the original recording is left (%d block checksums recomputed)", checked["checksums_recomputed"])
    if checked["checksums_wrong_in_recording"]:
        log.warning("  %d of the block checksums recomputed were already wrong in the staged file and are wrong in "
                    "the copy; their times are shifted", checked["checksums_wrong_in_recording"])
    log.info("  -> %s (%d bytes)", target.relative_to(output_dir), size)
    return target


# --- the run ------------------------------------------------------------------------------------------

def run(config: Config) -> list[Path]:
    """Shift every .mef file under INPUT_DIR into OUTPUT_DIR. Returns the copies; raises ShiftError."""
    input_dir, output_dir = Path(config.input_dir), Path(config.output_dir)
    if not input_dir.is_dir():
        raise ShiftError(f"INPUT_DIR does not exist: {input_dir}")
    staged = sorted(p for p in input_dir.rglob("*") if p.is_file())
    log.info("Staged in INPUT_DIR (%d files):", len(staged))
    for path in staged[:50]:
        log.info("  %s  %d bytes", path.relative_to(input_dir).as_posix(), path.stat().st_size)
    files = [p for p in staged if p.suffix.lower() == ".mef"]
    if not files:
        raise ShiftError("No .mef file was staged for this run.")
    output_dir.mkdir(parents=True, exist_ok=True)

    written, failed = [], []
    for source in files:
        staged_path = source.relative_to(input_dir).as_posix()
        log.info("%s", staged_path)
        try:
            written.append(shift_file(source, staged_path, config, output_dir))
        except (ShiftError, mef_header.MefError, OSError) as e:
            failed.append(staged_path)
            log.error("  NOT shifted: %s", e)
    if failed:
        raise ShiftError(f"{len(failed)} of {len(files)} .mef files were not shifted: {', '.join(failed)}")
    return written


def main() -> int:
    """Process exit code: 0 when every staged .mef file has its shifted copy in OUTPUT_DIR, 1 otherwise."""
    started = time.time()
    config = Config.from_env()
    log.info("mef-date-shift  input=%s  output=%s  start_date=%s  offset_days=%s  subject=%s  session=%s  task=%s",
             config.input_dir, config.output_dir, config.start_date, config.offset_days, config.subject,
             config.session, config.task)
    try:
        written = run(config)
    except ShiftError as e:
        log.error("mef-date-shift failed: %s", e)
        return 1
    except Exception as e:  # noqa: BLE001: anything unexpected still has to end with exit code 1 and a reason
        log.exception("mef-date-shift failed: %s", e)
        return 1
    log.info("Done in %.1fs: %d file%s", time.time() - started, len(written), "" if len(written) == 1 else "s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
