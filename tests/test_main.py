import datetime

import pytest

from processor import main as processor_main
from processor import mef_header
from processor.main import Config, ShiftError, folder_name, run
from tests.conftest import DAY, START, TO_2000, make_file, parts, stage

NESTED = "primary/sub-EX01/ses-postimplant/ieeg/EEG EKG1-Ref.mef"
FOLDER = "sub-EX01_ses-postimplant_task-clinical_recording-512Hz_ieeg-mef"


def config(dirs, **settings) -> Config:
    return Config(input_dir=str(dirs[0]), output_dir=str(dirs[1]), **settings)


def test_shifts_every_time_into_the_named_folder(dirs):
    source = stage(dirs[0], NESTED)
    written = run(config(dirs))
    assert written == [dirs[1] / FOLDER / "EEG EKG1-Ref.mef"]
    assert [p.relative_to(dirs[1]).as_posix() for p in dirs[1].rglob("*") if p.is_file()] == [
        f"{FOLDER}/EEG EKG1-Ref.mef"]                           # nothing else, no .part left
    copy, original = written[0].read_bytes(), source.read_bytes()
    assert len(copy) == len(original)
    header = copy[:1024]
    mef_header.check(header)
    assert mef_header.as_utc(mef_header.start_time(header)) == datetime.datetime(2000, 1, 1, 9, 30, 0)
    assert header[:408] == original[:408] and header[424:1020] == original[424:1020]
    before, after = parts(original), parts(copy)
    move = TO_2000 * DAY
    assert after["end"] == before["end"] + move
    assert after["block_times"] == [t + move for t in before["block_times"]]
    assert after["index_times"] == [t + move for t in before["index_times"]]
    assert all(after["block_checksums_right"])


def test_the_samples_are_copied_as_they_are(dirs):
    source = stage(dirs[0], NESTED)
    copy = run(config(dirs))[0].read_bytes()
    assert parts(copy)["samples"] == parts(source.read_bytes())["samples"]
    assert parts(copy)["table"] == parts(source.read_bytes())["table"]


def test_a_file_whose_times_cant_all_be_shifted_fails_the_run_and_leaves_nothing(dirs):
    data = bytearray(make_file())
    data[1024] ^= 0xFF                                          # the first block's checksum
    stage(dirs[0], NESTED, bytes(data))
    with pytest.raises(ShiftError, match="1 of 1"):
        run(config(dirs))
    assert not any(dirs[1].iterdir())


def test_a_copy_that_does_not_pass_the_check_is_not_left_in_the_output(dirs, monkeypatch):
    stage(dirs[0], NESTED)

    def header_only(recording, copy, header, days):             # as if the blocks had not been shifted
        recording.seek(1024)
        copy.write(recording.read())
        return 0
    monkeypatch.setattr(processor_main.mef_file, "shift_rest", header_only)
    with pytest.raises(ShiftError, match="1 of 1"):
        run(config(dirs))
    assert not [p for p in dirs[1].rglob("*") if p.is_file()]


def test_the_input_file_is_not_changed(dirs):
    source = stage(dirs[0], NESTED)
    before = source.read_bytes()
    run(config(dirs))
    assert source.read_bytes() == before


def test_folder_is_named_after_the_files_sampling_frequency(dirs):
    stage(dirs[0], "sub-01/ses-02/a.mef", make_file(hz=1024.0))
    assert run(config(dirs))[0].parent.name == "sub-01_ses-02_task-clinical_recording-1024Hz_ieeg-mef"


def test_a_flat_staged_file_needs_the_subject_parameter(dirs):
    stage(dirs[0], "EEG EKG1-Ref.mef")
    with pytest.raises(ShiftError, match="1 of 1"):
        run(config(dirs))
    assert not any(dirs[1].iterdir())
    written = run(config(dirs, subject="EX01", session="ses-postimplant"))
    assert written[0].parent.name == FOLDER


def test_session_is_left_out_when_nothing_names_it():
    assert folder_name(Config(subject="sub-01"), "a.mef", 512.0) == "sub-01_task-clinical_recording-512Hz_ieeg-mef"


def test_parameters_win_over_the_staged_path():
    name = folder_name(Config(subject="A1", session="B2", task="rest"), NESTED, 512.0)
    assert name == "sub-A1_ses-B2_task-rest_recording-512Hz_ieeg-mef"


@pytest.mark.parametrize("settings, reason", [
    ({"subject": "has space"}, "SUBJECT"),
    ({"task": "a_b"}, "TASK"),
])
def test_folder_name_refuses_labels_that_are_not_letters_and_digits(settings, reason):
    with pytest.raises(ShiftError, match=reason):
        folder_name(Config(**settings), NESTED, 512.0)


def test_two_subjects_in_the_staged_path_are_refused():
    with pytest.raises(ShiftError, match="more than one sub-"):
        folder_name(Config(), "sub-01/sub-02_x.mef", 512.0)


def test_offset_days_parameter_is_used_as_given(dirs):
    stage(dirs[0], NESTED)
    header = run(config(dirs, offset_days="-7"))[0].read_bytes()[:1024]
    assert mef_header.start_time(header) == START - 7 * DAY


@pytest.mark.parametrize("settings", [{"offset_days": "0"}, {"offset_days": "1.5"}, {"start_date": "01/01/2000"}])
def test_bad_shift_parameters_fail_the_run(dirs, settings):
    stage(dirs[0], NESTED)
    with pytest.raises(ShiftError):
        run(config(dirs, **settings))
    assert not any(dirs[1].iterdir())


def test_a_file_already_on_the_start_date_is_refused(dirs):
    stage(dirs[0], NESTED, make_file(start=START + TO_2000 * DAY))
    with pytest.raises(ShiftError):
        run(config(dirs))


def test_a_file_that_is_not_mef_2_fails_the_run(dirs):
    stage(dirs[0], NESTED, make_file(version=(3, 0)))
    with pytest.raises(ShiftError, match="1 of 1"):
        run(config(dirs))
    assert not any(dirs[1].iterdir())


def test_no_mef_file_fails_the_run(dirs):
    (dirs[0] / "notes.txt").write_text("x")
    with pytest.raises(ShiftError, match="No .mef file"):
        run(config(dirs))


def test_two_files_of_the_same_name_are_not_written_over_each_other(dirs):
    stage(dirs[0], "sub-01/a/x.mef")
    stage(dirs[0], "sub-01/b/x.mef")
    with pytest.raises(ShiftError, match="1 of 2"):
        run(config(dirs))


def test_main_reads_the_environment_and_returns_the_exit_code(dirs, monkeypatch):
    stage(dirs[0], "EEG EKG1-Ref.mef")
    for name in ("START_DATE", "OFFSET_DAYS", "SUBJECT", "SESSION", "TASK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("INPUT_DIR", str(dirs[0]))
    monkeypatch.setenv("OUTPUT_DIR", str(dirs[1]))
    assert processor_main.main() == 1                           # flat file and no SUBJECT
    monkeypatch.setenv("SUBJECT", "EX01")
    monkeypatch.setenv("SESSION", "")                           # an empty value is the default, "auto"
    assert processor_main.main() == 0
    assert (dirs[1] / "sub-EX01_task-clinical_recording-512Hz_ieeg-mef" / "EEG EKG1-Ref.mef").is_file()
