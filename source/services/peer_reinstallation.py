"""Start a separate installation after key loss without erasing the old DB."""
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from migrations import validate_current_schema


def create_clean_database(source, destination):
    from services.side_by_side import plain_path, publish_new_database, require_owned_database
    source, destination = require_owned_database(source), plain_path(destination)
    if source == destination or destination.exists():
        raise FileExistsError('เลือกชื่อฐานข้อมูลใหม่ ข้อมูลเดิมจะไม่ถูกเขียนทับ')
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.komi-new-', suffix='.sqlite3', dir=destination.parent)
    os.close(descriptor)
    try:
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as old, closing(sqlite3.connect(temporary)) as new:
            old.execute('BEGIN')
            validate_current_schema(old)
            schema = old.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 ELSE 2 END, name").fetchall()
            for (statement,) in schema:
                new.execute(statement)
            new.executemany('INSERT INTO schema_migrations VALUES(?,?,?)', old.execute('SELECT * FROM schema_migrations').fetchall())
            new.execute(f'PRAGMA user_version={int(old.execute("PRAGMA user_version").fetchone()[0])}')
            new.commit()
            validate_current_schema(new)
            if new.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                raise ValueError('ฐานข้อมูลใหม่ตรวจสอบไม่ผ่าน')
        # Atomic exclusive publish. A concurrent file creation is never replaced.
        publish_new_database(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return destination


def enrollment_return_path(current, config_path):
    """แสดงทางกลับเฉพาะฐานใหม่ที่เคยยืนยันผ่าน Wizard บนเครื่องนี้"""
    from product_namespace import ENV_PREFIX
    from runtime_config import _toml_values
    from services.side_by_side import plain_path

    if os.environ.get(ENV_PREFIX + 'DB_PATH', '').strip():
        return None
    pair = _toml_values(plain_path(config_path)).get('enrollment_return')
    if (isinstance(pair, list) and len(pair) == 2 and all(isinstance(p, str) for p in pair)
            and Path(pair[0]) == current and Path(pair[1]) != current):
        return Path(pair[1])
    return None


def select_enrollment_database(source, destination, config_path, *, returning=False):
    """เปลี่ยนเพียงฐานที่จะใช้เมื่อเปิดโปรแกรมครั้งถัดไป ไม่คัดลอกข้อมูลหรือตัวตน"""
    from database import get_db_path
    from product_namespace import ENV_PREFIX
    from runtime_config import load_runtime_settings, save_runtime_database_path
    from services.peer_enrollment import check_enrollment_database
    from services.side_by_side import require_owned_database

    source = require_owned_database(source)
    destination = require_owned_database(destination)
    if (os.environ.get(ENV_PREFIX + 'DB_PATH', '').strip()
            or Path(get_db_path()).resolve() != source
            or load_runtime_settings(config_path=config_path).db_path != source):
        raise ValueError('ฐานที่เปิดอยู่ไม่ตรงกับไฟล์ตั้งค่า กรุณาตรวจสอบตำแหน่งฐานข้อมูล')
    if returning:
        if enrollment_return_path(source, config_path) != destination:
            raise ValueError('ไม่พบทางกลับไปยังฐานเดิมที่เลือกไว้')
    else:
        from services.peer_enrollment import EnrollmentDatabaseInUse

        # ระหว่างเลือกไฟล์ อาจมีการบันทึกสมาชิกที่ยังต้องรอต้นทางตอบรับ
        try:
            check_enrollment_database(source)
        except EnrollmentDatabaseInUse as error:
            if error.reason == 'pending':
                raise ValueError('กำลังรอการยืนยันสมาชิกจากเครื่องต้นทาง จึงยังเปลี่ยนฐานไม่ได้') from error
        else:
            raise ValueError('ฐานปัจจุบันว่างอยู่แล้ว ให้กลับไปตรวจการเข้ากลุ่มอีกครั้ง')
    with closing(sqlite3.connect(destination.as_uri() + '?mode=ro', uri=True)) as conn:
        validate_current_schema(conn)
        if conn.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise ValueError('ฐานข้อมูลปลายทางไม่ผ่านการตรวจสอบ')
        if not returning and conn.execute('SELECT 1 FROM settings LIMIT 1').fetchone():
            raise ValueError('ฐานใหม่มีการตั้งค่าแล้ว กรุณาเลือกไฟล์ใหม่')
    check_enrollment_database(source if returning else destination)
    return save_runtime_database_path(destination, config_path=config_path,
                                      enrollment_previous=None if returning else source)
