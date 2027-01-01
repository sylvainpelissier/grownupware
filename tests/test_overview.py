"""Which open zones belong to a partition: an area number on EVO, bits on the MG6250."""

import pytest
from paradox.hardware.evo import Panel_EVO192

from grownupware.session import PanelSession


class Alarm:
    def __init__(self, panel):
        self.panel = panel


def partitions_of(panel, zone):
    session = PanelSession()
    session.alarm = Alarm(panel)
    return [pid for pid in range(1, 9) if session.zone_in_partition(zone, pid)]


@pytest.mark.parametrize("area", range(1, 9))
def test_evo_zone_is_in_one_area(area):
    evo = Panel_EVO192.__new__(Panel_EVO192)
    assert partitions_of(evo, {"partition": area}) == [area]


@pytest.mark.parametrize("value, expected", [(1, [1]), (2, [2]), (3, [1, 2])])
def test_mg6250_zone_can_be_in_both_partitions(value, expected):
    assert [p for p in partitions_of(object(), {"partition": value}) if p < 3] == expected


@pytest.mark.parametrize("zone", [{}, {"partition": None}, {"partition": 0}])
def test_zone_without_a_partition_is_shown_everywhere(zone):
    evo = Panel_EVO192.__new__(Panel_EVO192)
    assert partitions_of(evo, zone) == partitions_of(object(), zone) == list(range(1, 9))
