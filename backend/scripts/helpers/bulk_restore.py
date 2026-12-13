"""Batch only raw-row storage while retaining the original saved-CSV importer."""


class ImportCursor:
    def __init__(self, cursor, station_id):
        self.cursor = cursor
        cursor.execute(
            'SELECT r.sensor_id,r.interval_start_utc,r.interval_end_utc,r.record_sha256,r.revision '
            'FROM raw_observations r JOIN sensors s ON s.id=r.sensor_id WHERE s.station_id=%s FOR UPDATE',
            (station_id,),
        )
        self.existing = {}
        for sensor, start, end, checksum, revision in cursor.fetchall():
            self.existing.setdefault((sensor, start, end), []).append((checksum, revision))
        self.cached_result = None
        self.pending = []
        self.insert_sql = None

    @property
    def lastrowid(self):
        return self.cursor.lastrowid

    def execute(self, sql, args=None):
        self.cached_result = None
        if sql.startswith('SELECT record_sha256, revision FROM raw_observations '):
            self.cached_result = self.existing.get(tuple(args), [])
            return len(self.cached_result)
        if sql.startswith('INSERT INTO `raw_observations` '):
            columns = [c.strip().strip('`') for c in sql.split('(', 1)[1].split(')', 1)[0].split(',')]
            row = dict(zip(columns, args))
            key = (row['sensor_id'], row['interval_start_utc'], row['interval_end_utc'])
            self.existing.setdefault(key, []).append((row['record_sha256'], row['revision']))
            if self.insert_sql is not None and self.insert_sql != sql:
                raise ValueError('Raw import columns changed within a batch')
            self.insert_sql = sql
            self.pending.append(args)
            return 1
        return self.cursor.execute(sql, args)

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        if self.cached_result is not None:
            return self.cached_result
        return self.cursor.fetchall()

    def flush(self):
        if self.pending:
            self.cursor.executemany(self.insert_sql, self.pending)
            self.pending.clear()
