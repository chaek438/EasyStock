"""Orders, addressable stock and product media added in schema version 3."""

from sqlalchemy import CheckConstraint as Check, Index, UniqueConstraint as Unique, func

from .models import MAX_STOCK, Product, Supplier, User, Warehouse, db, now, timestamp


class WarehouseAccess(db.Model):
    __tablename__ = 'warehouse_access'
    user_id = db.Column(db.ForeignKey('users.id'), primary_key=True)
    warehouse_id = db.Column(db.ForeignKey('warehouses.id'), primary_key=True)


class ProductBarcode(db.Model):
    __tablename__ = 'product_barcodes'
    product_id = db.Column(db.ForeignKey('products.id'), primary_key=True)
    code = db.Column(db.String(64), nullable=False, unique=True)


class ProductPhoto(db.Model):
    __tablename__ = 'product_photos'
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.ForeignKey('products.id'), nullable=False, index=True)
    label = db.Column(db.String(120), nullable=False)
    primary = db.Column(db.Boolean, nullable=False, default=False)
    jpeg = db.deferred(db.Column(db.LargeBinary, nullable=False))
    thumbnail = db.deferred(db.Column(db.LargeBinary, nullable=False))
    __table_args__ = (
        Index('uq_product_primary_photo', 'product_id', unique=True, sqlite_where=primary.is_(True)),
        {'sqlite_autoincrement': True},
    )

    def public(self):
        url = f'/api/products/{self.product_id}/photos/{self.id}'
        return dict(id=self.id, label=self.label, primary=self.primary, url=url, thumbnail=url + '?size=thumb')


class DemoAssetPack(db.Model):
    __tablename__ = 'demo_asset_packs'
    key = db.Column(db.String(64), primary_key=True)


class Location(db.Model):
    __tablename__ = 'warehouse_locations'
    id = db.Column(db.Integer, primary_key=True)
    warehouse_id = db.Column(db.ForeignKey('warehouses.id'), nullable=False)
    zone = db.Column(db.String(30), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(100), nullable=False, default='')
    __table_args__ = (Unique('warehouse_id', 'zone', 'code'),)

    def public(self):
        return dict(id=self.id, warehouse_id=self.warehouse_id, zone=self.zone, code=self.code,
                    name=self.name, address=f'{self.zone} / {self.code}')


class Trace(db.Model):
    __tablename__ = 'stock_traces'
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.ForeignKey('products.id'), nullable=False, index=True)
    lot = db.Column(db.String(64), nullable=False, default='')
    serial = db.Column(db.String(64), nullable=False, default='')
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    __table_args__ = (
        Check("lot != '' OR serial != ''"),
        Index('uq_stock_trace_lot', 'product_id', 'lot', unique=True, sqlite_where=serial == ''),
        Index('uq_stock_trace_serial', 'product_id', 'serial', unique=True, sqlite_where=serial != ''),
    )


class Bucket(db.Model):
    __tablename__ = 'stock_buckets'
    id = db.Column(db.Integer, primary_key=True)
    warehouse_id = db.Column(db.ForeignKey('warehouses.id'), nullable=False)
    product_id = db.Column(db.ForeignKey('products.id'), nullable=False)
    location_id = db.Column(db.ForeignKey('warehouse_locations.id'))
    trace_id = db.Column(db.ForeignKey('stock_traces.id'))
    quantity = db.Column(db.Integer, nullable=False, default=0)
    reserved = db.Column(db.Integer, nullable=False, default=0)
    trace = db.relationship(Trace, lazy='joined')
    location = db.relationship(Location, lazy='joined')
    __table_args__ = (
        Check(f'quantity BETWEEN 0 AND {MAX_STOCK}'),
        Check('reserved BETWEEN 0 AND quantity'),
        Index('uq_stock_bucket', warehouse_id, product_id, func.coalesce(location_id, 0),
              func.coalesce(trace_id, 0), unique=True),
        Index('ix_stock_bucket_product_trace', product_id, trace_id),
    )

    def public(self):
        return dict(id=self.id, product_id=self.product_id, location_id=self.location_id,
                    location=self.location.public()['address'] if self.location else 'Без комірки',
                    lot=self.trace.lot if self.trace else '', serial=self.trace.serial if self.trace else '',
                    quantity=self.quantity, reserved=self.reserved, available=self.quantity - self.reserved)


FLOW_KINDS = ('purchase', 'sale', 'transfer')
FLOW_STATUSES = ('open', 'partial', 'received', 'reserved', 'picked', 'shipped', 'part_returned',
                 'returned', 'transit', 'cancelled', 'closed')


class Order(db.Model):
    __tablename__ = 'warehouse_orders'
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(16), nullable=False)
    status = db.Column(db.String(16), nullable=False, default='open')
    warehouse_id = db.Column(db.ForeignKey('warehouses.id'), nullable=False, index=True)
    destination_id = db.Column(db.ForeignKey('warehouses.id'), index=True)
    supplier_id = db.Column(db.ForeignKey('suppliers.id'))
    customer = db.Column(db.String(150), nullable=False, default='')
    note = db.Column(db.String(500), nullable=False, default='')
    author_id = db.Column(db.ForeignKey('users.id'), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    revision = db.Column(db.Integer, nullable=False, default=0)
    author = db.relationship(User, lazy='joined')
    warehouse = db.relationship(Warehouse, foreign_keys=[warehouse_id], lazy='joined')
    destination = db.relationship(Warehouse, foreign_keys=[destination_id], lazy='joined')
    supplier = db.relationship(Supplier, lazy='joined')
    lines = db.relationship('OrderLine', order_by='OrderLine.id')
    __table_args__ = (
        Check(f'kind IN {FLOW_KINDS!r}'), Check(f'status IN {FLOW_STATUSES!r}'),
        Check("(kind = 'transfer') = (destination_id IS NOT NULL)"),
        Check('destination_id IS NULL OR destination_id != warehouse_id'),
        Check("(kind = 'purchase') = (supplier_id IS NOT NULL)"),
        Check("(kind = 'sale') = (customer != '')"),
        Check('revision >= 0'),
    )

    @property
    def number(self):
        return f"{dict(purchase='ЗК', sale='КЗ', transfer='ПМ')[self.kind]}-{self.id:06d}"

    def public(self):
        return dict(id=self.id, kind=self.kind, number=self.number, status=self.status,
                    warehouse_id=self.warehouse_id, warehouse=self.warehouse.name,
                    destination_id=self.destination_id, destination=self.destination.name if self.destination else None,
                    supplier=self.supplier.name if self.supplier else None, customer=self.customer,
                    note=self.note, author=self.author.name, created_at=timestamp(self.created_at),
                    revision=self.revision)


class OrderLine(db.Model):
    __tablename__ = 'warehouse_order_lines'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.ForeignKey('warehouse_orders.id'), nullable=False)
    product_id = db.Column(db.ForeignKey('products.id'), nullable=False, index=True)
    source_bucket_id = db.Column(db.ForeignKey('stock_buckets.id'))
    quantity = db.Column(db.Integer, nullable=False)
    processed = db.Column(db.Integer, nullable=False, default=0)
    product = db.relationship(Product, lazy='joined')
    allocations = db.relationship('Allocation', order_by='Allocation.id')
    __table_args__ = (Unique('order_id', 'product_id'), Check(f'quantity BETWEEN 1 AND {MAX_STOCK}'),
                      Check('processed BETWEEN 0 AND quantity'))

    def public(self):
        return dict(id=self.id, product_id=self.product_id, product=self.product.name, sku=self.product.sku,
                    unit=self.product.unit, quantity=self.quantity, processed=self.processed,
                    source_bucket_id=self.source_bucket_id, allocations=[a.public() for a in self.allocations])


class Allocation(db.Model):
    __tablename__ = 'warehouse_order_allocations'
    id = db.Column(db.Integer, primary_key=True)
    line_id = db.Column(db.ForeignKey('warehouse_order_lines.id'), nullable=False, index=True)
    bucket_id = db.Column(db.ForeignKey('stock_buckets.id'), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    returned = db.Column(db.Integer, nullable=False, default=0)
    bucket = db.relationship(Bucket, lazy='joined')
    __table_args__ = (Unique('line_id', 'bucket_id'), Check(f'quantity BETWEEN 1 AND {MAX_STOCK}'),
                      Check('returned BETWEEN 0 AND quantity'))

    def public(self):
        trace, location = self.bucket.trace, self.bucket.location
        return dict(id=self.id, bucket_id=self.bucket_id, quantity=self.quantity, returned=self.returned,
                    lot=trace.lot if trace else '', serial=trace.serial if trace else '',
                    location=location.public()['address'] if location else 'Без комірки')


class OrderEvent(db.Model):
    __tablename__ = 'warehouse_order_events'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.ForeignKey('warehouse_orders.id'), nullable=False)
    revision = db.Column(db.Integer, nullable=False)
    action = db.Column(db.String(16), nullable=False)
    user_id = db.Column(db.ForeignKey('users.id'), nullable=False)
    note = db.Column(db.String(500), nullable=False, default='')
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    user = db.relationship(User, lazy='joined')
    changes = db.relationship('InventoryChange', order_by='InventoryChange.id', back_populates='event')
    order = db.relationship(Order)
    __table_args__ = (Unique('order_id', 'revision'),)

    def public(self):
        return dict(id=self.id, revision=self.revision, action=self.action, note=self.note,
                    author=self.user.name, created_at=timestamp(self.created_at),
                    changes=[change.public() for change in self.changes])


class InventoryChange(db.Model):
    __tablename__ = 'stock_bucket_history'
    id = db.Column(db.Integer, primary_key=True)
    bucket_id = db.Column(db.ForeignKey('stock_buckets.id'), nullable=False, index=True)
    event_id = db.Column(db.ForeignKey('warehouse_order_events.id'), index=True)
    movement_id = db.Column(db.ForeignKey('stock_movements.id'), unique=True)
    user_id = db.Column(db.ForeignKey('users.id'), nullable=False)
    delta = db.Column(db.Integer, nullable=False)
    action = db.Column(db.String(16), nullable=False)
    note = db.Column(db.String(500), nullable=False, default='')
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    bucket = db.relationship(Bucket, lazy='joined')
    user = db.relationship(User, lazy='joined')
    event = db.relationship(OrderEvent, lazy='joined', back_populates='changes')
    movement = db.relationship('StockMovement')
    __table_args__ = (Check('delta != 0'),)

    def public(self):
        trace, location = self.bucket.trace, self.bucket.location
        return dict(id=self.id, warehouse_id=self.bucket.warehouse_id, product_id=self.bucket.product_id,
                    location=location.public()['address'] if location else 'Без комірки',
                    lot=trace.lot if trace else '', serial=trace.serial if trace else '',
                    order_id=self.event.order_id if self.event else None,
                    delta=self.delta, action=self.action, movement_id=self.movement_id,
                    note=self.note, author=self.user.name, created_at=timestamp(self.created_at))
