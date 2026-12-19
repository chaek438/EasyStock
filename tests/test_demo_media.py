from io import BytesIO

from PIL import Image
from sqlalchemy import update

from easystock.demo_media import install_demo_photos
from easystock.models import User, db
from easystock.seed import DEMO_PRODUCTS
from test_phase2 import ok, photo_bytes


def test_demo_pack_covers_catalog_and_is_visible_to_regular_users(app, login):
    with app.app_context():
        assert install_demo_photos() == len(DEMO_PRODUCTS)
    manager, _ = login('manager')
    rows = ok(manager.get('/api/products'))['items']
    assert {row['sku'] for row in rows} == {sku for sku, *_ in DEMO_PRODUCTS}
    for row in rows:
        primary = row['primary_photo']
        assert primary is not None
        gallery = ok(manager.get(f"/api/products/{row['id']}/photos"))['items']
        assert [(photo['id'], photo['primary']) for photo in gallery] == [(primary['id'], True)]
        assert gallery[0]['label']
        for path in (primary['url'], primary['thumbnail']):
            result = manager.get(path)
            assert result.status_code == 200 and result.mimetype == 'image/jpeg'
            with Image.open(BytesIO(result.data)) as picture:
                picture.verify()
    dashboard = ok(manager.get('/api/dashboard'))
    assert dashboard['low_products'] and all(row['primary_photo'] for row in dashboard['low_products'])


def test_existing_demo_keeps_custom_photo_and_user_deletion(app, admin):
    client, headers = admin
    original_products = ok(client.get('/api/products'))['items']
    custom = ok(client.post('/api/products/1/photos', headers=headers, data={
        'photo': (BytesIO(photo_bytes()), 'mine.png'), 'label': 'Моє фото',
    }), 201)
    with app.app_context():
        assert install_demo_photos() == len(DEMO_PRODUCTS) - 1
    assert ok(client.get('/api/products/1/photos'))['items'] == [custom]
    row = ok(client.get('/api/products/2/photos'))['items'][0]
    ok(client.delete(row['url'], headers=headers))
    with app.app_context():
        assert install_demo_photos() == 0
    assert not ok(client.get('/api/products/2/photos'))['items']
    assert [(p['sku'], p['quantity']) for p in ok(client.get('/api/products'))['items']] == [
        (p['sku'], p['quantity']) for p in original_products
    ]


def test_normal_database_with_same_product_names_is_not_populated(app, admin):
    client, _ = admin
    with app.app_context():
        db.session.execute(update(User).values(email=User.role + '@example.test'))
        db.session.commit()
        assert install_demo_photos() == 0
    assert all(row['primary_photo'] is None for row in ok(client.get('/api/products'))['items'])
