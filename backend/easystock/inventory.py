"""Maintain the warehouse total and the quantities in its individual bins together."""

import re

from sqlalchemy import func

from .balances import change_balance, snapshot
from .models import Stock, StockMovement, db
from .phase2_models import Bucket, InventoryChange, Location, Trace
from .validation import ApiError, integer, text


def identifier_text(data, field, size, *, required=False):
    value = text(data, field, size, required).upper()
    if value and not re.fullmatch(r'[A-ZА-ЯІЇЄҐ0-9][-A-ZА-ЯІЇЄҐ0-9_./ ]*', value):
        raise ApiError(f'{field}: використовуйте літери, цифри, пробіл, крапку, /, - або _.')
    if len(value) > size:
        raise ApiError(f'{field}: перевищено довжину коду.')
    return value


def location_for(warehouse_id, raw_id):
    if raw_id in (None, ''):
        return None
    key = integer(raw_id, 'Комірка', 1)
    location = db.session.get(Location, key)
    if not location or location.warehouse_id != warehouse_id:
        raise ApiError('Комірку не знайдено на цьому складі.', 404)
    return location


def stock_buckets(product_id, warehouse_id):
    return db.select(Bucket).where(Bucket.product_id == product_id, Bucket.warehouse_id == warehouse_id)


def default_bucket(product_id, warehouse_id):
    """Lazily put unaddressed stock from older releases or the demo into a bin."""
    row = db.session.scalar(stock_buckets(product_id, warehouse_id)
                            .where(Bucket.location_id.is_(None), Bucket.trace_id.is_(None)))
    if row is None:
        quantity, _ = snapshot(product_id, warehouse_id)
        row = Bucket(product_id=product_id, warehouse_id=warehouse_id, quantity=quantity, reserved=0)
        db.session.add(row)
        db.session.flush()
    return row


def bucket_for(product_id, warehouse_id, location=None, trace=None):
    default = default_bucket(product_id, warehouse_id)
    if location is None and trace is None:
        return default
    location_id = location.id if location else None
    trace_id = trace.id if trace else None
    row = db.session.scalar(stock_buckets(product_id, warehouse_id)
                            .where(Bucket.location_id == location_id, Bucket.trace_id == trace_id))
    if row is None:
        row = Bucket(product_id=product_id, warehouse_id=warehouse_id,
                     location=location, trace=trace, quantity=0, reserved=0)
        db.session.add(row)
        db.session.flush()
    return row


def get_source(product_id, warehouse_id, raw_id):
    if raw_id in (None, ''):
        return default_bucket(product_id, warehouse_id)
    row = db.session.get(Bucket, integer(raw_id, 'Рядок залишку', 1))
    if not row or row.product_id != product_id or row.warehouse_id != warehouse_id:
        raise ApiError('Рядок залишку не знайдено на цьому складі для цього товару.', 404)
    return row


def reserved_total(product_id, warehouse_id):
    return db.session.scalar(db.select(func.coalesce(func.sum(Bucket.reserved), 0))
                             .where(Bucket.product_id == product_id, Bucket.warehouse_id == warehouse_id))


def check_quantity(bucket, product, delta):
    available = bucket.quantity - bucket.reserved
    if delta < 0 and -delta > available:
        raise ApiError(f'Недостатньо товару {product.sku}: доступно {available} {product.unit} '
                       'у вибраному залишку. Резерви інших замовлень та інші комірки недоступні.', 409)


def legacy_balance(product, warehouse_id, delta, expected_revision=None):
    if not delta:
        return change_balance(product, warehouse_id, delta, expected_revision)
    bucket = default_bucket(product.id, warehouse_id)
    if expected_revision is not None and snapshot(product.id, warehouse_id)[1] != expected_revision:
        # Preserve the explicit inventory conflict even if the bucket is now empty.
        return change_balance(product, warehouse_id, delta, expected_revision)
    check_quantity(bucket, product, delta)
    balance = change_balance(product, warehouse_id, delta, expected_revision)
    bucket.quantity += delta
    return balance


def record_change(bucket, delta, user, action, note, event=None, movement=None):
    db.session.add(InventoryChange(bucket=bucket, event=event, movement=movement,
                                   user_id=user.id, delta=delta, action=action, note=note))


def apply_bucket(bucket, product, delta, user, movement_type, *, event=None, note=''):
    check_quantity(bucket, product, delta)
    balance = change_balance(product, bucket.warehouse_id, delta)
    bucket.quantity += delta
    journal_note = (' · '.join(x for x in (event.order.number, event.note) if x)[:500] if event else note)
    movement = StockMovement(product_id=product.id, warehouse_id=bucket.warehouse_id,
                             user_id=user.id, type=movement_type, quantity=abs(delta),
                             balance_after=balance, note=journal_note)
    record_change(bucket, delta, user, event.action if event else 'writeoff',
                  event.note if event else note, event, movement)


def receive_buckets(product_id, warehouse_id, location, quantity, data):
    lot = identifier_text(data, 'lot', 64)
    serials = data.get('serials', [])
    if not isinstance(serials, list) or len(serials) > 100:
        raise ApiError('Додайте не більше 100 серійних номерів за одне приймання.')
    if serials:
        if len(serials) != quantity:
            raise ApiError('Кількість серійних номерів має збігатися з кількістю прийнятих одиниць.')
        codes = [identifier_text({'serial': raw}, 'serial', 64, required=True) for raw in serials]
        if len(codes) != len(set(codes)):
            raise ApiError('Серійний номер повторюється у списку.', 409)
        used = db.session.scalar(db.select(Trace.serial).where(Trace.product_id == product_id,
                                                              Trace.serial.in_(codes)).limit(1))
        if used:
            raise ApiError(f'Одиницю з серійним номером {used} уже зареєстровано.', 409)
        traces = [Trace(product_id=product_id, lot=lot, serial=code) for code in codes]
        db.session.add_all(traces)
        db.session.flush()
        return [(bucket_for(product_id, warehouse_id, location, trace), 1) for trace in traces]
    trace = None
    if lot:
        trace = db.session.scalar(db.select(Trace).where(Trace.product_id == product_id,
                                                         Trace.lot == lot, Trace.serial == ''))
        if trace is None:
            trace = Trace(product_id=product_id, lot=lot)
            db.session.add(trace)
            db.session.flush()
    return [(bucket_for(product_id, warehouse_id, location, trace), quantity)]


def check_revision(product_id, warehouse_id, data):
    _, revision = snapshot(product_id, warehouse_id)
    if revision != integer(data.get('revision'), 'Версія залишку'):
        raise ApiError('Залишок змінився. Оновіть картку товару й повторіть дію.', 409)


def move_inside(product, warehouse_id, data, user):
    check_revision(product.id, warehouse_id, data)
    source = get_source(product.id, warehouse_id, data.get('bucket_id'))
    location = location_for(warehouse_id, data.get('location_id'))
    if (location.id if location else None) == source.location_id:
        raise ApiError('Оберіть іншу комірку.')
    quantity = integer(data.get('quantity'), minimum=1)
    check_quantity(source, product, -quantity)
    target = bucket_for(product.id, warehouse_id, location, source.trace)
    note = text(data, 'note', 500, False)
    source.quantity -= quantity
    target.quantity += quantity
    record_change(source, -quantity, user, 'relocate_out', note)
    record_change(target, quantity, user, 'relocate_in', note)
    db.session.execute(db.update(Stock).where(Stock.product_id == product.id, Stock.warehouse_id == warehouse_id)
                       .values(revision=Stock.revision + 1).execution_options(synchronize_session=False))
    return target


def writeoff_bucket(product, warehouse_id, data, user):
    check_revision(product.id, warehouse_id, data)
    source = get_source(product.id, warehouse_id, data.get('bucket_id'))
    quantity = integer(data.get('quantity'), minimum=1)
    note = text(data, 'note', 500)
    apply_bucket(source, product, -quantity, user, 'writeoff', note=note)
    return source
