from datetime import datetime, time

import pytest

from custom_components.gerador_gn.models import (
    GnError,
    GnSchedule,
    GnStatus,
    ScheduleKind,
    encode_clock,
    encode_timer,
)

from .board import SCHEDULE, STATUS_BASIC, STATUS_FULL


def test_full_status():
    s = GnStatus.parse(f"HTTP/1.0 200 OK\r\n\r\n\r\n{STATUS_FULL}\r\n\r\n")
    assert (s.battery, s.error, s.hour_meter, s.firmware) == (13.2, "sem_erro", 0, "Es2020-44")
    assert (s.load_on_grid, s.running, s.grid, s.cooling) == (True, False, True, False)
    assert (s.automatic, s.remote, s.minutes_since_refuel) == (True, False, 0)
    assert s.supply == "rede"
    assert s.timers == dict(
        zip(range(1, 13), (20, 3, 5, 4, 30, 30, 7, 10, 8, 0, 0, 1), strict=True)
    )


def test_basic_status_has_other_positions():
    s = GnStatus.parse(STATUS_BASIC)
    assert (s.battery, s.hour_meter, s.firmware) == (13.1, 2, "gl2001-38")
    assert (s.load_on_grid, s.running, s.grid, s.automatic) == (True, False, True, True)
    assert (s.remote, s.minutes_since_refuel) == (None, None)


@pytest.mark.parametrize("index", [1, 10, 11, 12, 13, 14, 15, 16, 18, 21, 25])
@pytest.mark.parametrize("garbage", ["", "0x1", "\xff01", "-01", "²"])
def test_corrupted_field_is_an_error_not_zero(index, garbage):
    fields = STATUS_FULL.split("*")
    fields[index] = garbage
    with pytest.raises(GnError):
        GnStatus.parse("*".join(fields))


def test_flag_out_of_range():
    fields = STATUS_FULL.split("*")
    fields[15] = "007"
    with pytest.raises(GnError):
        GnStatus.parse("*".join(fields))


CORE = len("*".join(STATUS_FULL.split("*")[:22])) + 1  # até o modo remoto


@pytest.mark.parametrize("cut", range(1, CORE))
def test_truncated_status_never_parses(cut):
    with pytest.raises(GnError):
        GnStatus.parse(STATUS_FULL[:cut])


def test_older_firmware_without_the_optional_timers():
    s = GnStatus.parse(STATUS_FULL[:CORE])
    assert (s.grid, s.remote) == (True, False)
    assert max(s.timers) == 9


@pytest.mark.parametrize("index", [*range(1, 10), *range(11, 17), 18, 20, 21, 22, 24, 25])
def test_lost_byte_is_an_error(index):
    fields = STATUS_FULL.split("*")
    fields[index] = fields[index][1:]
    with pytest.raises(GnError):
        GnStatus.parse("*".join(fields))


def test_each_flag_comes_from_its_own_field():
    names = {13: "load_on_grid", 14: "running", 15: "grid", 16: "cooling", 18: "automatic"}
    for index in names:
        fields = STATUS_FULL.split("*")
        for other in names:
            fields[other] = "001" if other == index else "000"
        status = GnStatus.parse("*".join(fields))
        assert [n for n in names.values() if getattr(status, n)] == [names[index]]


def test_weak_battery_without_leading_zero():
    assert GnStatus.parse(STATUS_FULL.replace("*132*", "*95*")).battery == 9.5


def test_refuel_counter_is_in_tens_of_minutes():
    assert GnStatus.parse(STATUS_FULL.replace("*0000*", "*0007*")).minutes_since_refuel == 70


def test_schedule():
    s = GnSchedule.parse(SCHEDULE)
    assert (s.kind, s.days, s.window) == (ScheduleKind.NONE, [], None)
    assert s.board_time == datetime(2026, 12, 24, 12, 31)


def test_schedule_fields_in_board_order():
    s = GnSchedule.parse("CONFIGPAGO&*133*003*01*02*03*04*05*06*07*08*24*12*26*05*12*31*")
    assert (s.block_start, s.run_start) == (time(1, 2), time(3, 4))
    assert (s.block_end, s.run_end) == (time(5, 6), time(7, 8))
    assert s.kind is ScheduleKind.BLOCK  # com as duas ativas, mostra a que impede a partida


def test_board_with_invalid_times_can_be_read_and_fixed():
    s = GnSchedule.parse("CONFIGPAGO&*003*000*99*99*24*00*00*00*00*60*00*00*00*00*00*00*")
    assert (s.window, s.board_time) == (None, None)
    assert s.with_program(ScheduleKind.RUN, ["dom"], time(1), time(2)).window == (time(1), time(2))


def test_program_round_trip():
    base = GnSchedule.parse(SCHEDULE)
    run = base.with_program(ScheduleKind.RUN, ["seg", "sab"], time(18, 5), time(21))
    assert run.encode() == "133000" + "0000" + "1805" + "0000" + "2100"
    assert (run.kind, run.days, run.window) == (
        ScheduleKind.RUN,
        ["seg", "sab"],
        (time(18, 5), time(21)),
    )
    # trocar de tipo desliga o outro, mas guarda dias e horários dele
    block = run.with_program(ScheduleKind.BLOCK, ["dom"], time(22), time(7))
    assert block.encode() == "132003" + "2200" + "1805" + "0700" + "2100"
    assert block.with_program(ScheduleKind.NONE, [], None, None).kind is ScheduleKind.NONE


@pytest.mark.parametrize(
    ("days", "start", "end"),
    [
        ([], time(1), time(2)),
        (["seg"], time(1), time(1)),
        (["seg"], None, time(1)),
        (["seg"], time(18, 0, 10), time(18, 0, 40)),
    ],
)
def test_invalid_program(days, start, end):
    with pytest.raises(ValueError, match="programação"):
        GnSchedule.parse(SCHEDULE).with_program(ScheduleKind.RUN, days, start, end)


def test_clock_matches_what_the_board_reported():
    # a placa devolveu 24*12*26*05*12*31 numa quinta-feira
    assert encode_clock(datetime(2026, 12, 24, 12, 31)) == "241226051231"
    assert encode_clock(datetime(2026, 12, 27, 0, 0))[6:8] == "01"  # domingo


@pytest.mark.parametrize(("code", "value"), [(1, 0), (1, 251), (11, 11), (12, 0), (13, 1), (0, 1)])
def test_timer_out_of_range(code, value):
    with pytest.raises(ValueError, match="não aceita"):
        encode_timer(code, value)


def test_timer_encoding():
    assert encode_timer(1, 20) == "GM01&00020"
    assert encode_timer(10, 0) == "GM10&00000"
