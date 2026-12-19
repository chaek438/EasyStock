"""Install the bundled pictures once, and only for the existing demo catalog."""

import json
import logging
from http.client import HTTPException
from pathlib import Path

from .balances import lock_writes
from .public_media import prepare_previews
from .models import Product, User, db
from .phase2_models import DemoAssetPack, ProductPhoto
from .photos import normalize
from .seed import DEMO_PRODUCTS

PACK = 'demo-product-photos-1'
DIRECTORY = Path(__file__).with_name('demo_photos')
DEMO_EMAILS = ('admin@easystock.local', 'keeper@easystock.local', 'manager@easystock.local')


def install_demo_photos():
    if db.session.get(DemoAssetPack, PACK) or not db.session.scalar(
        db.select(User.id).where(User.email.in_(DEMO_EMAILS)).limit(1)
    ):
        return 0

    labels = json.loads((DIRECTORY / 'labels.json').read_text(encoding='utf-8'))
    # An intact offline ZIP needs neither a network connection nor the source manifest.
    def missing():
        return [sku for sku in labels if not (DIRECTORY / (sku + '.jpg')).is_file()]

    if missing():
        try:
            # Avoid holding the SQLite write lock while retrieving public images.
            prepare_previews(DIRECTORY)
            remaining = missing()
            if remaining:
                raise ValueError('Missing bundled images: ' + ', '.join(remaining))
        except (OSError, ValueError, HTTPException) as error:
            logging.getLogger(__name__).warning(
                'Demo photos are not ready: %s. Retry the demo with an Internet connection, '
                'or copy backend/easystock/demo_photos from the full ZIP.', error)
            return 0

    lock_writes()
    # A second process may have installed the pack while we waited for SQLite.
    if db.session.get(DemoAssetPack, PACK):
        db.session.rollback()
        return 0
    query = db.select(Product.id, Product.sku, Product.name).where(
        Product.sku.in_(labels), Product.archived.is_(False),
        ~db.select(ProductPhoto.id).where(ProductPhoto.product_id == Product.id).exists(),
    )
    demo_names = {sku: name for sku, name, *_ in DEMO_PRODUCTS}
    installed = 0
    for product_id, sku, name in db.session.execute(query).all():
        if name != demo_names.get(sku):
            continue
        with (DIRECTORY / f'{sku}.jpg').open('rb') as photo:
            jpeg, thumbnail = normalize(photo)
        db.session.add(ProductPhoto(product_id=product_id, label=labels[sku], primary=True,
                                    jpeg=jpeg, thumbnail=thumbnail))
        installed += 1
    # Keep deletions intentional: subsequent starts never restore a deleted picture.
    db.session.add(DemoAssetPack(key=PACK))
    db.session.commit()
    return installed
