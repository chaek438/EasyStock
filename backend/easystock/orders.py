"""Apply one order transition under the same writer lock as legacy stock changes."""

from sqlalchemy.orm import selectinload

from .balances import get_warehouse, lock_writes
from .inventory import (apply_bucket, bucket_for, default_bucket, get_source, location_for,
                        receive_buckets, stock_buckets)
from .models import Product, Supplier, db
from .phase2_models import Allocation, Bucket, FLOW_KINDS, Order, OrderEvent, OrderLine
from .validation import ApiError, integer, text
from .warehouse_access import allowed_warehouses, check_access, default_warehouse


def get_order(identifier):
    order = db.session.get(Order, identifier)
    if not order:
        raise ApiError('Замовлення не знайдено.', 404)
    scope = allowed_warehouses()
    if scope is not None and order.warehouse_id not in scope and order.destination_id not in scope:
        raise ApiError('У вас немає доступу до цього замовлення.', 403)
    return order


def details(order):
    events = db.session.scalars(db.select(OrderEvent).where(OrderEvent.order_id == order.id)
                                .options(selectinload(OrderEvent.changes)).order_by(OrderEvent.revision))
    return dict(**order.public(), items=[line.public() for line in order.lines],
                events=[event.public() for event in events])


def create(data, user):
    lock_writes()
    kind = data.get('kind')
    if kind not in FLOW_KINDS:
        raise ApiError('Оберіть тип замовлення.')
    source = get_warehouse(data.get('warehouse_id', default_warehouse(user)))
    check_access(source.id, user)
    destination, supplier, customer = None, None, ''
    if kind == 'transfer':
        destination = get_warehouse(data.get('destination_id'))
        if source.id == destination.id:
            raise ApiError('Оберіть два різні склади.')
    if kind == 'purchase':
        supplier = db.session.get(Supplier, integer(data.get('supplier_id'), 'Постачальник', 1))
        if not supplier:
            raise ApiError('Постачальника не знайдено.', 404)
    if kind == 'sale':
        customer = text(data, 'customer', 150)
    raw = data.get('items')
    if not isinstance(raw, list) or not 1 <= len(raw) <= 50:
        raise ApiError('Додайте від 1 до 50 позицій.')
    order = Order(kind=kind, warehouse=source, destination=destination, supplier=supplier,
                  customer=customer, author_id=user.id, note=text(data, 'note', 500, False))
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ApiError('Некоректна позиція замовлення.')
        product_id = integer(item.get('product_id'), 'Товар', 1)
        product = db.session.get(Product, product_id)
        if not product or product.archived:
            raise ApiError('Товар не знайдено або його архівовано.', 404)
        if product_id in seen:
            raise ApiError('Товар можна додати до замовлення лише один раз.')
        seen.add(product_id)
        source_bucket = None
        if kind != 'purchase' and item.get('source_bucket_id') not in (None, ''):
            source_bucket = get_source(product_id, source.id, item['source_bucket_id'])
        order.lines.append(OrderLine(product=product, quantity=integer(item.get('quantity'), minimum=1),
                                     source_bucket_id=source_bucket.id if source_bucket else None))
    db.session.add(order)
    db.session.flush()
    db.session.add(OrderEvent(order=order, revision=0, action='create', user_id=user.id, note=order.note))
    return order


def allocate(order):
    for line in order.lines:
        default_bucket(line.product_id, order.warehouse_id)
        query = stock_buckets(line.product_id, order.warehouse_id).where(Bucket.quantity > Bucket.reserved)
        if line.source_bucket_id is not None:
            query = query.where(Bucket.id == line.source_bucket_id)
        buckets = db.session.scalars(query.order_by(Bucket.id)).all()
        remaining = line.quantity
        for bucket in buckets:
            allocated = min(remaining, bucket.quantity - bucket.reserved)
            if allocated:
                bucket.reserved += allocated
                line.allocations.append(Allocation(bucket=bucket, quantity=allocated))
                remaining -= allocated
            if not remaining:
                break
        if remaining:
            raise ApiError(f'{line.product.sku}: потрібно {line.quantity}, доступно {line.quantity - remaining}.', 409)


def lines_allocations(order):
    return ((line, allocation) for line in order.lines for allocation in line.allocations)


def deduct_allocations(order, event, user, movement_type):
    for line, allocation in lines_allocations(order):
        allocation.bucket.reserved -= allocation.quantity
        apply_bucket(allocation.bucket, line.product, -allocation.quantity, user, movement_type, event=event)
        line.processed += allocation.quantity


def receive_purchase(order, event, data, user):
    line_id = integer(data.get('line_id'), 'Позиція', 1)
    line = next((line for line in order.lines if line.id == line_id), None)
    if line is None:
        raise ApiError('Позицію не знайдено в замовленні.', 404)
    quantity = integer(data.get('quantity'), minimum=1)
    if quantity > line.quantity - line.processed:
        raise ApiError('Не можна прийняти більше, ніж залишилося за замовленням.', 409)
    location = location_for(order.warehouse_id, data.get('location_id'))
    for bucket, units in receive_buckets(line.product_id, order.warehouse_id, location, quantity, data):
        apply_bucket(bucket, line.product, units, user, 'receipt', event=event)
    line.processed += quantity
    order.status = 'received' if all(line.processed == line.quantity for line in order.lines) else 'partial'


def receive_return(order, event, data, user):
    identifier = integer(data.get('allocation_id'), 'Позиція відвантаження', 1)
    result = next(((line, allocation) for line, allocation in lines_allocations(order)
                   if allocation.id == identifier), None)
    if result is None:
        raise ApiError('Цю позицію не відвантажували за замовленням.', 404)
    line, allocation = result
    quantity = integer(data.get('quantity'), minimum=1)
    if quantity > allocation.quantity - allocation.returned:
        raise ApiError('Не можна повернути більше, ніж відвантажено за цією позицією.', 409)
    location = (location_for(order.warehouse_id, data['location_id']) if 'location_id' in data
                else allocation.bucket.location)
    bucket = bucket_for(line.product_id, order.warehouse_id, location, allocation.bucket.trace)
    # A physical return brings an archived item back into stock and the catalog.
    line.product.archived = False
    apply_bucket(bucket, line.product, quantity, user, 'receipt', event=event)
    allocation.returned += quantity
    order.status = ('returned' if all(a.returned == a.quantity for _, a in lines_allocations(order))
                    else 'part_returned')


ALLOWED = {
    ('purchase', 'open'): {'receive', 'cancel'},
    ('purchase', 'partial'): {'receive', 'close'},
    ('sale', 'open'): {'reserve', 'cancel'},
    ('sale', 'reserved'): {'pick', 'cancel'},
    ('sale', 'picked'): {'ship', 'cancel'},
    ('sale', 'shipped'): {'return'},
    ('sale', 'part_returned'): {'return'},
    ('transfer', 'open'): {'dispatch', 'cancel'},
    ('transfer', 'transit'): {'receive'},
}


def transition(identifier, action, data, user):
    lock_writes()
    order = get_order(identifier)
    warehouse = order.destination_id if order.kind == 'transfer' and action == 'receive' else order.warehouse_id
    check_access(warehouse, user)
    if order.revision != integer(data.get('revision'), 'Версія замовлення'):
        raise ApiError('Замовлення змінилося. Оновіть його перед повторною дією.', 409)
    if action not in ALLOWED.get((order.kind, order.status), set()):
        raise ApiError('Ця дія недоступна для поточного стану замовлення.', 409)
    order.revision += 1
    event = OrderEvent(order=order, revision=order.revision, action=action, user_id=user.id,
                       note=text(data, 'note', 500, False))
    db.session.add(event)
    if action == 'cancel':
        for _, allocation in lines_allocations(order):
            allocation.bucket.reserved -= allocation.quantity
        order.status = 'cancelled'
    elif action == 'close':
        order.status = 'closed'
    elif action == 'reserve':
        allocate(order)
        order.status = 'reserved'
    elif action == 'pick':
        order.status = 'picked'
    elif action == 'ship':
        deduct_allocations(order, event, user, 'writeoff')
        order.status = 'shipped'
    elif action == 'return':
        receive_return(order, event, data, user)
    elif action == 'dispatch':
        allocate(order)
        deduct_allocations(order, event, user, 'transfer_out')
        order.status = 'transit'
    elif order.kind == 'purchase':
        receive_purchase(order, event, data, user)
    else:
        location = location_for(order.destination_id, data.get('location_id'))
        for line, allocation in lines_allocations(order):
            bucket = bucket_for(line.product_id, order.destination_id, location, allocation.bucket.trace)
            apply_bucket(bucket, line.product, allocation.quantity, user, 'transfer_in', event=event)
        order.status = 'received'
    return order
