"""Per-warehouse access keeps legacy accounts working until explicitly scoped."""

from flask import g
from sqlalchemy import delete

from .models import MAIN_WAREHOUSE_ID, Warehouse, db
from .phase2_models import WarehouseAccess
from .validation import ApiError, integer


def allowed_warehouses(user=None):
    user = g.user if user is None else user
    if user.role == 'admin':
        return None
    ids = tuple(db.session.scalars(db.select(WarehouseAccess.warehouse_id)
                                  .where(WarehouseAccess.user_id == user.id).order_by(WarehouseAccess.warehouse_id)))
    return ids or None


def default_warehouse(user=None):
    ids = allowed_warehouses(user)
    return MAIN_WAREHOUSE_ID if ids is None else ids[0]


def can_access(identifier, user=None):
    ids = allowed_warehouses(user)
    return ids is None or identifier in ids


def check_access(identifier, user=None):
    if not can_access(identifier, user):
        raise ApiError('У вас немає доступу до цього складу.', 403)


def set_access(user, values):
    if values is None:
        values = []
    if not isinstance(values, list) or len(values) > 100:
        raise ApiError('Оберіть не більше 100 дозволених складів.')
    ids = {integer(value, 'Склад', 1) for value in values}
    if user.role == 'admin' and ids:
        raise ApiError('Адміністратор завжди має доступ до всіх складів.')
    for identifier in ids:
        if not db.session.get(Warehouse, identifier):
            raise ApiError('Склад не знайдено.', 404)
    db.session.execute(delete(WarehouseAccess).where(WarehouseAccess.user_id == user.id))
    db.session.add_all(WarehouseAccess(user_id=user.id, warehouse_id=identifier) for identifier in sorted(ids))


def user_with_access(user):
    scope = allowed_warehouses(user)
    return dict(**user.public(), warehouse_ids=list(scope) if scope else [])
