"""AiVacuwise: database indexes for the queries the dashboards run most often.

PostgreSQL does not index foreign key columns by itself, so lookups such as
"the latest check-in of each evacuee" or "the latest GPS ping of a tracker"
had to read whole tables. These indexes make those lookups fast as the
records grow during an evacuation.

ensure() runs once at startup. CREATE INDEX IF NOT EXISTS is safe to run
every time, works on PostgreSQL (laptop and cloud) and SQLite (tests), and
never changes or deletes any data. A table that does not exist yet is skipped.
"""

from sqlalchemy import text

from database import engine

INDEXES = [
    # (index name, table, columns)
    ("ix_checkin_records_evacuee_id_id", "checkin_records", "evacuee_id, id"),
    ("ix_checkin_records_center_id", "checkin_records", "evacuation_center_id"),
    ("ix_gps_pings_tracker_id_timestamp", "gps_pings", "tracker_id, timestamp"),
    ("ix_tracker_pings_tracker_id", "tracker_pings", "tracker_id"),
    ("ix_trackers_assigned_evacuee_id", "trackers", "assigned_evacuee_id"),
    ("ix_evacuees_registered_barangay_id", "evacuees", "registered_barangay_id"),
    ("ix_evacuees_household_id", "evacuees", "household_id"),
    ("ix_evacuation_centers_barangay_id", "evacuation_centers", "barangay_id"),
    ("ix_transfers_evacuee_id", "transfers", "evacuee_id"),
    ("ix_incidents_barangay_id", "incidents", "barangay_id"),
]


def ensure(bind=None):
    """Creates any missing index. Returns how many statements succeeded."""
    bind = bind or engine
    try:
        with bind.connect():
            pass
    except Exception as exc:  # database offline: try once only, so startup stays fast
        print(f"db_indexes: database not reachable, skipped: {str(exc).splitlines()[0]}")
        return 0
    done = 0
    for name, table, cols in INDEXES:
        try:
            with bind.begin() as conn:
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({cols})"))
            done += 1
        except Exception as exc:  # table missing or database offline: the app still starts
            print(f"db_indexes: skipped {name}: {str(exc).splitlines()[0]}")
    return done


ensure()
