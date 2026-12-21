"""Crew station policy shared by live observation and future replay."""
import math
import os

STATIONS = ('fwd', 'aft', 'all')


def initial_station(override=None):
    value = override or os.environ.get('NSTS_STATION', 'all')
    if value in ('both', 'auto'):
        return 'all'
    if value not in STATIONS:
        raise ValueError(f'Unknown crew station {value!r}')
    return value


def cabin_levels(inventory, station):
    """Return octave SPL targets, using mean band power for Both."""
    profiles = {row['id']: row for row in inventory['sounds']}
    def levels(name):
        return profiles['cabin.' + name]['spectrum']['linear_db_spl']
    if station == 'fwd':
        return levels('forward')
    if station == 'aft':
        return levels('aft')
    if station != 'all':
        raise ValueError(station)
    return [10 * math.log10((10**(f/10) + 10**(a/10)) / 2)
            for f, a in zip(levels('forward'), levels('aft'))]


def control_audible(station, source_station):
    """Unknown or shared controls remain eligible once per operation."""
    return station == 'all' or source_station is None or station == source_station
