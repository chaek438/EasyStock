"""Authenticated warehouse orders, stock traceability and addressable storage."""

from flask import Blueprint, g, jsonify, request
from sqlalchemy import or_

from . import orders
from .auth import require
from .balances import lock_writes, snapshot
from .inventory import identifier_text, move_inside, stock_buckets, writeoff_bucket
from .models import Product, Warehouse, db
from .phase2_models import Bucket, FLOW_KINDS, FLOW_STATUSES, InventoryChange, Location, Order, Trace
from .routes import body, get, paginate, warehouse_filter
from .validation import ApiError, integer, text
from .warehouse_access import allowed_warehouses

phase2_api = Blueprint('orders', __name__)


@phase2_api.get('/orders')
@require()
def list_orders():
    query = db.select(Order)
    if request.args.get('warehouse_id'):
        identifier = warehouse_filter().id
        query = query.where(or_(Order.warehouse_id == identifier, Order.destination_id == identifier))
    scope = allowed_warehouses()
    if scope is not None:
        query = query.where(or_(Order.warehouse_id.in_(scope), Order.destination_id.in_(scope)))
    if kind := request.args.get('kind'):
        if kind not in FLOW_KINDS:
            raise ApiError('Невідомий вид замовлення.')
        query = query.where(Order.kind == kind)
    if status := request.args.get('status'):
        if status not in FLOW_STATUSES:
            raise ApiError('Невідомий стан замовлення.')
        query = query.where(Order.status == status)
    if number := request.args.get('number', '').strip().upper():
        prefix, sep, key = number.partition('-')
        if sep:
            kind = dict(ЗК='purchase', КЗ='sale', ПМ='transfer').get(prefix)
            if not kind:
                raise ApiError('Номер замовлення має формат ЗК-000001, КЗ-000001 або ПМ-000001.')
            query = query.where(Order.kind == kind)
        query = query.where(Order.id == integer(key if sep else prefix, 'Номер замовлення', 1))
    return paginate(query.order_by(Order.id.desc()))


@phase2_api.get('/orders/<int:identifier>')
@require()
def order_details(identifier):
    return jsonify(orders.details(orders.get_order(identifier)))


@phase2_api.post('/orders')
@require('admin', 'keeper')
def create_order():
    order = orders.create(body(), g.user)
    db.session.commit()
    return jsonify(orders.details(order)), 201


@phase2_api.post('/orders/<int:identifier>/<action>')
@require('admin', 'keeper')
def order_action(identifier, action):
    if not any(action in choices for choices in orders.ALLOWED.values()):
        raise ApiError('Дію не знайдено.', 404)
    order = orders.transition(identifier, action, body(), g.user)
    db.session.commit()
    return jsonify(orders.details(order))


@phase2_api.get('/transfer-destinations')
@require('admin', 'keeper')
def transfer_destinations():
    # Naming a recipient warehouse doesn't grant access to its balances or documents.
    return jsonify(items=[dict(id=w.id, code=w.code, name=w.name)
                          for w in db.session.scalars(db.select(Warehouse).order_by(Warehouse.id))])


def locations_query(warehouse_id):
    return db.select(Location).where(Location.warehouse_id == warehouse_id).order_by(Location.zone, Location.code)


@phase2_api.get('/locations')
@require()
def list_locations():
    warehouse = warehouse_filter()
    return jsonify(items=[x.public() for x in db.session.scalars(locations_query(warehouse.id))])


@phase2_api.post('/locations')
@require('admin')
def create_location():
    warehouse = warehouse_filter()
    data = body()
    zone = identifier_text(data, 'zone', 30, required=True)
    code = identifier_text(data, 'code', 30, required=True)
    lock_writes()
    if db.session.scalar(locations_query(warehouse.id).where(Location.zone == zone, Location.code == code)):
        raise ApiError('Комірка з таким кодом уже є в цій зоні.', 409)
    location = Location(warehouse_id=warehouse.id, zone=zone, code=code, name=text(data, 'name', 100, False))
    db.session.add(location)
    db.session.commit()
    return jsonify(location.public()), 201


@phase2_api.get('/inventory/<int:product_id>')
@require()
def inventory(product_id):
    warehouse = warehouse_filter()
    get(Product, product_id)
    quantity, revision = snapshot(product_id, warehouse.id)
    query = stock_buckets(product_id, warehouse.id)
    rows = db.session.scalars(query.order_by(Bucket.id)).all()
    items = [row.public() for row in rows if row.quantity]
    if not rows and quantity:
        items.append(dict(id=None, product_id=product_id, location_id=None, location='Без комірки',
                          lot='', serial='', quantity=quantity, reserved=0, available=quantity))
    return jsonify(items=items, revision=revision)


@phase2_api.post('/inventory/<int:product_id>/relocate')
@require('admin', 'keeper')
def relocate(product_id):
    lock_writes()
    warehouse = warehouse_filter()
    target = move_inside(get(Product, product_id), warehouse.id, body(), g.user)
    db.session.commit()
    return jsonify(target.public())


@phase2_api.post('/inventory/<int:product_id>/writeoff')
@require('admin', 'keeper')
def inventory_writeoff(product_id):
    lock_writes()
    warehouse = warehouse_filter()
    source = writeoff_bucket(get(Product, product_id), warehouse.id, body(), g.user)
    db.session.commit()
    return jsonify(source.public())


@phase2_api.get('/inventory/<int:product_id>/history')
@require()
def inventory_history(product_id):
    get(Product, product_id)
    query = db.select(InventoryChange).join(Bucket).where(Bucket.product_id == product_id)
    if request.args.get('warehouse_id'):
        query = query.where(Bucket.warehouse_id == warehouse_filter().id)
    scope = allowed_warehouses()
    if scope is not None:
        query = query.where(Bucket.warehouse_id.in_(scope))
    lot = identifier_text(request.args, 'lot', 64)
    serial = identifier_text(request.args, 'serial', 64)
    if lot or serial:
        query = query.join(Trace)
        if lot:
            query = query.where(Trace.lot == lot)
        if serial:
            query = query.where(Trace.serial == serial)
    return paginate(query.order_by(InventoryChange.id.desc()))
