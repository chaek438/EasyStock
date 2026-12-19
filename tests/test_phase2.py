from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
from pathlib import Path
import sqlite3
from threading import Barrier

from PIL import Image
import pytest

from easystock import create_app
from easystock.models import db
from easystock.schema import ensure_schema


def ok(response, status=200):
    assert response.status_code == status, response.get_json()
    return response.get_json()


def order(actor, kind, quantity, product=1, warehouse=1, **extra):
    client, headers = actor
    fields = dict(purchase={'supplier_id': 1}, sale={'customer': 'Демо клієнт'},
                  transfer={'destination_id': 2})[kind]
    bucket = extra.pop('bucket_id', None)
    return ok(client.post('/api/orders', headers=headers, json={
        **fields, 'kind': kind, 'warehouse_id': warehouse, **extra,
        'items': [{'product_id': product, 'quantity': quantity, 'source_bucket_id': bucket}],
    }), 201)


def step(actor, record, action, expected=200, **extra):
    client, headers = actor
    return ok(client.post(f"/api/orders/{record['id']}/{action}", headers=headers,
                          json=dict(revision=record['revision'], **extra)), expected)


def place(actor, warehouse=1, code='A-01'):
    client, headers = actor
    return ok(client.post(f'/api/locations?warehouse_id={warehouse}', headers=headers,
                          json=dict(zone='А', code=code)), 201)


def inventory(actor, product=1, warehouse=1):
    return ok(actor[0].get(f'/api/inventory/{product}?warehouse_id={warehouse}'))['items']


def stock(actor, product=1, warehouse=1):
    item = ok(actor[0].get(f'/api/products/{product}?warehouse_id={warehouse}'))
    return item['quantity'], item['reserved'], item['available']


def test_purchase_sale_and_return_preserve_lot_and_prevent_duplicate_actions(admin):
    client, headers = admin
    location = place(admin)
    po = order(admin, 'purchase', 10, product=10)
    line = po['items'][0]['id']
    first = step(admin, po, 'receive', line_id=line, quantity=4, lot='LOT-A',
                 location_id=location['id'], note='Накладна А')
    assert first['status'] == 'partial'
    step(admin, po, 'receive', 409, line_id=line, quantity=4, lot='LOT-A', location_id=location['id'])
    step(admin, first, 'receive', 409, line_id=line, quantity=7, lot='LOT-B')
    whole = step(admin, first, 'receive', line_id=line, quantity=6, lot='LOT-B', location_id=location['id'])
    assert whole['status'] == 'received'
    by_lot = {x['lot']: x for x in inventory(admin, 10)}
    assert {x: b['quantity'] for x, b in by_lot.items()} == {'LOT-A': 4, 'LOT-B': 6}
    sale = order(admin, 'sale', 3, product=10, bucket_id=by_lot['LOT-A']['id'])
    reserved = step(admin, sale, 'reserve')
    assert stock(admin, 10) == (10, 3, 7)
    assert reserved['items'][0]['allocations'][0]['lot'] == 'LOT-A'
    second = order(admin, 'sale', 2, product=10, bucket_id=by_lot['LOT-A']['id'])
    step(admin, second, 'reserve', 409)
    step(admin, reserved, 'ship', 409)
    picked = step(admin, reserved, 'pick')
    shipped = step(admin, picked, 'ship')
    assert stock(admin, 10) == (7, 0, 7)
    assert shipped['status'] == 'shipped'
    allocation_id = shipped['items'][0]['allocations'][0]['id']
    partial = step(admin, shipped, 'return', allocation_id=allocation_id, quantity=1)
    assert partial['status'] == 'part_returned'
    step(admin, partial, 'return', 409, allocation_id=allocation_id, quantity=3)
    returned = step(admin, partial, 'return', allocation_id=allocation_id, quantity=2)
    assert returned['status'] == 'returned'
    assert stock(admin, 10) == (10, 0, 10)
    ledger = ok(client.get('/api/inventory/10/history?lot=LOT-A'))['items']
    assert [(x['action'], x['delta'], x['lot']) for x in ledger] == [
        ('return', 2, 'LOT-A'), ('return', 1, 'LOT-A'), ('ship', -3, 'LOT-A'), ('receive', 4, 'LOT-A'),
    ]
    assert [x['order_id'] for x in reversed(ledger)] == [po['id'], sale['id'], sale['id'], sale['id']]
    assert all(x['movement_id'] for x in ledger)
    assert 'Накладна А' == ledger[-1]['note']
    assert sum(x['quantity'] for x in inventory(admin, 10)) == 10


def test_concurrent_reservation_and_legacy_stock_are_protected(admin, login):
    client, headers = admin
    first, second = order(admin, 'sale', 13), order(admin, 'sale', 13)
    actors = [login('keeper'), login('keeper')]
    barrier = Barrier(2)

    def reserve(item):
        (worker, token), record = item
        barrier.wait(timeout=10)
        return worker.post(f"/api/orders/{record['id']}/reserve", headers=token,
                           json={'revision': record['revision']})

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(reserve, zip(actors, [first, second])))
    assert sorted(response.status_code for response in outcomes) == [200, 409]
    assert stock(admin) == (17, 13, 4)
    assert client.post('/api/stock/writeoff', headers=headers, json=dict(product_id=1, quantity=5)).status_code == 409
    address = place(admin)
    row = inventory(admin)[0]
    assert client.post('/api/inventory/1/relocate', headers=headers,
                       json=dict(revision=0, bucket_id=row['id'], location_id=address['id'], quantity=5)).status_code == 409
    winner = next(x.json for x in outcomes if x.status_code == 200)
    step(admin, winner, 'cancel')
    assert stock(admin) == (17, 0, 17)
    relocation = ok(client.post('/api/inventory/1/relocate', headers=headers,
                                 json=dict(revision=0, bucket_id=row['id'], location_id=address['id'], quantity=5)))
    assert relocation['quantity'] == 5
    assert stock(admin) == (17, 0, 17)
    assert [x['quantity'] for x in inventory(admin)] == [12, 5]
    stale_move = client.post('/api/inventory/1/relocate', headers=headers,
                             json=dict(revision=0, bucket_id=row['id'], location_id=address['id'], quantity=5))
    assert stale_move.status_code == 409
    removal = ok(client.post('/api/inventory/1/writeoff', headers=headers,
                             json=dict(revision=1, bucket_id=relocation['id'], quantity=2, note='Брак')))
    assert removal['quantity'] == 3 and stock(admin) == (15, 0, 15)
    assert ok(client.get('/api/inventory/1/history'))['items'][0]['note'] == 'Брак'


def test_serials_and_two_stage_transfer_with_separate_warehouse_roles(admin, login):
    client, headers = admin
    source, destination = place(admin), place(admin, warehouse=2, code='B-01')
    po = order(admin, 'purchase', 3, product=10)
    fields = dict(line_id=po['items'][0]['id'], location_id=source['id'])
    step(admin, po, 'receive', 400, **fields, quantity=2, serials=['s-1'])
    step(admin, po, 'receive', 409, **fields, quantity=2, serials=['s-1', 'S-1'])
    partial = step(admin, po, 'receive', **fields, quantity=2, serials=['s-1', 's-2'], lot='SERIALS')
    step(admin, partial, 'receive', 409, **fields, quantity=1, serials=['S-2'])
    step(admin, partial, 'receive', **fields, quantity=1, serials=['S-3'])
    ok(client.put('/api/users/2', headers=headers, json={'warehouse_ids': [1]}))
    source_actor = login('keeper')
    ok(client.put('/api/users/3', headers=headers, json={'role': 'keeper', 'warehouse_ids': [2]}))
    destination_actor = login('manager')
    source_client, source_headers = source_actor
    dest_client, _ = destination_actor
    selected = next(x for x in inventory(source_actor, 10) if x['serial'] == 'S-2')
    transfer = order(source_actor, 'transfer', 1, product=10, bucket_id=selected['id'])
    step(destination_actor, transfer, 'dispatch', 403)
    transit = step(source_actor, transfer, 'dispatch')
    assert transit['status'] == 'transit'
    step(source_actor, transit, 'receive', 403, location_id=destination['id'])
    assert stock(admin, 10) == (2, 0, 2) and stock(admin, 10, 2) == (0, 0, 0)
    assert [x['id'] for x in ok(dest_client.get('/api/warehouses'))['items']] == [2]
    assert ok(dest_client.get('/api/products/10'))['warehouse_id'] == 2
    assert dest_client.get('/api/products/10?warehouse_id=1').status_code == 403
    assert dest_client.get('/api/dashboard?warehouse_id=1').status_code == 403
    assert dest_client.get('/api/locations?warehouse_id=1').status_code == 403
    assert dest_client.get(f"/api/orders/{po['id']}").status_code == 403
    assert {x['id'] for x in ok(dest_client.get('/api/orders'))['items']} == {transfer['id']}
    assert b'SSD-480' not in dest_client.get('/api/data/history.csv').data
    assert source_client.post('/api/stock/receipt', headers=source_headers,
                              json={'warehouse_id': 2, 'product_id': 10, 'quantity': 1}).status_code == 403
    received = step(destination_actor, transit, 'receive', location_id=destination['id'])
    assert received['status'] == 'received'
    step(destination_actor, transit, 'receive', 409, location_id=destination['id'])
    assert stock(admin, 10, 2) == (1, 0, 1)
    row = inventory(destination_actor, 10, 2)[0]
    assert (row['serial'], row['lot'], row['location_id']) == ('S-2', 'SERIALS', destination['id'])
    ledger = ok(client.get('/api/inventory/10/history?serial=S-2'))['items']
    assert [x['action'] for x in ledger] == ['receive', 'dispatch', 'receive']
    allowed_only = ok(dest_client.get('/api/inventory/10/history?serial=S-2'))['items']
    assert len(allowed_only) == 1 and allowed_only[0]['warehouse_id'] == 2
    step(admin, po, 'receive', 409, **fields, quantity=1, serials=['S-2'])


def photo_bytes(color='blue'):
    image = Image.new('RGB', (480, 320), color)
    buffer = BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()


def test_gallery_primary_barcode_permissions_and_backup(admin, login, app, tmp_path):
    client, headers = admin
    member, member_headers = login('manager')
    original = ok(client.get('/api/products/1'))
    barcode = '04820000123456'
    payload = dict(original, barcode=barcode)
    ok(client.put('/api/products/1', headers=headers, json=payload))
    assert [r['id'] for r in ok(member.get('/api/products?q='+barcode))['items']] == [1]
    second_product = ok(client.get('/api/products/2'))
    ok(client.put('/api/products/2', headers=headers, json=dict(second_product, barcode=barcode)), 409)
    path = '/api/products/1/photos'
    assert app.test_client().get(path).status_code == 401
    assert member.post(path, headers=member_headers, data={'photo': (BytesIO(photo_bytes()), 'test.png')}).status_code == 403
    assert client.post(path, data={'photo': (BytesIO(photo_bytes()), 'test.png')}).status_code == 403
    ok(client.post(path, headers=headers, data={'photo': (BytesIO(b'<svg onload="x()"/>'), 'fake.jpg')}), 400)
    ok(client.post(path, headers=headers, data={'photo': (BytesIO(b'0' * (5 * 1024 * 1024 + 1)), 'long.png')}), 413)
    one = ok(client.post(path, headers=headers, data={'photo': (BytesIO(photo_bytes()), 'front.png'), 'label': 'Вигляд спереду'}), 201)
    two = ok(client.post(path, headers=headers, data={'photo': (BytesIO(photo_bytes('red')), 'back.png'), 'label': 'Задня панель'}), 201)
    assert one['primary'] and not two['primary']
    thumb = member.get(one['thumbnail'])
    assert thumb.mimetype == 'image/jpeg' and thumb.headers['Cache-Control'] == 'private, no-store'
    with Image.open(BytesIO(thumb.data)) as picture:
        assert picture.size == (240, 160)
    assert member.get(one['url'].replace('/1/photos/', '/2/photos/')).status_code == 404
    ok(client.put(two['url']+'/primary', headers=headers))
    matched = ok(member.get('/api/products?barcode='+barcode))['items'][0]
    assert matched['primary_photo']['id'] == two['id']
    assert len(ok(member.get(path))['items']) == 2
    snapshot = tmp_path / 'phase2-snapshot.db'
    snapshot.write_bytes(client.get('/api/data/backup').data)
    with closing(sqlite3.connect(snapshot)) as copy:
        assert copy.execute('SELECT length(jpeg) FROM product_photos WHERE id=?', (two['id'],)).fetchone()[0] > 0
        assert copy.execute('SELECT code FROM product_barcodes').fetchone() == (barcode,)
    ok(client.delete(two['url'], headers=headers))
    assert ok(member.get('/api/products/1'))['primary_photo']['id'] == one['id']
    assert member.get(two['url']).status_code == 404
    ok(client.delete(one['url'], headers=headers))
    assert ok(member.get('/api/products/1'))['primary_photo'] is None


def test_phase1_migration_retains_existing_stock_and_sessions_are_not_copied(tmp_path):
    database = tmp_path / 'version-2.db'
    fixture = Path(__file__).parent / 'fixtures' / 'schema_v2.sql'
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(fixture.read_text(encoding='utf-8'))
        connection.executescript("""
            INSERT INTO users VALUES (1,'Склад','old@example.test','hash','admin',1);
            INSERT INTO auth_sessions VALUES ('old-token',1,'old-csrf','2027-01-01');
            INSERT INTO categories VALUES (1,'Категорія','категорія');
            INSERT INTO products VALUES (1,'OLD-1','Старий товар','старий товар',1,NULL,12000,2,'шт.',0,'2026-01-01');
            INSERT INTO warehouses VALUES (2,'OLD','Склад №2','Адреса');
            INSERT INTO stock (id, product_id, warehouse_id, quantity, revision) VALUES (7,1,2,23,5);
        """)
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///' + str(database)})
    with app.app_context():
        backup = ensure_schema()
        assert backup and '-before-phase2-' in backup.name
        assert ensure_schema() is None
        db.engine.dispose()
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute('PRAGMA user_version').fetchone() == (3,)
        assert connection.execute('SELECT warehouse_id, quantity, revision FROM stock').fetchall() == [(2, 23, 5)]
        assert connection.execute('SELECT count(*) FROM auth_sessions').fetchone() == (1,)
        assert not connection.execute('PRAGMA foreign_key_check').fetchone()
    with closing(sqlite3.connect(backup)) as connection:
        assert connection.execute('PRAGMA user_version').fetchone() == (2,)
        assert connection.execute('SELECT count(*) FROM auth_sessions').fetchone() == (0,)
        assert connection.execute('SELECT quantity FROM stock').fetchone() == (23,)
        assert not connection.execute("SELECT name FROM sqlite_master WHERE name='warehouse_orders'").fetchone()
