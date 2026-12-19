"""Store decoded, normalized product pictures inside the backup-safe SQLite database."""

from io import BytesIO

from flask import Blueprint, jsonify, request, send_file
from PIL import Image, ImageOps

from .auth import require
from .balances import lock_writes
from .models import Product, db
from .phase2_models import ProductPhoto
from .routes import get
from .validation import ApiError, text

photo_api = Blueprint('photos', __name__)
MAX_UPLOAD = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_IMAGES = 8
FORMATS = ('JPEG', 'PNG', 'WEBP')


def encode_jpeg(image):
    buffer = BytesIO()
    image.save(buffer, 'JPEG', quality=85, optimize=True)
    return buffer.getvalue()


def normalize(stream):
    try:
        with Image.open(stream, formats=FORMATS) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ApiError('Фото має містити не більше 16 мегапікселів.', 413)
            if getattr(image, 'n_frames', 1) != 1:
                raise ApiError('Додайте звичайне фото без анімації.')
            oriented = ImageOps.exif_transpose(image)
            oriented.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            rgba = oriented.convert('RGBA')
            # Re-encode pixels on a plain canvas without original metadata or streams.
            canvas = Image.new('RGB', rgba.size, 'white')
            canvas.paste(rgba, mask=rgba.getchannel('A'))
            full = encode_jpeg(canvas)
            canvas.thumbnail((240, 240), Image.Resampling.LANCZOS)
            return full, encode_jpeg(canvas)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ApiError('Фото має містити не більше 16 мегапікселів.', 413) from error
    except (OSError, ValueError, SyntaxError, TypeError) as error:
        raise ApiError('Не вдалося прочитати фото. Використовуйте JPEG, PNG або WebP.') from error


def photo_query(product_id):
    return db.select(ProductPhoto).where(ProductPhoto.product_id == product_id)


def photo_for(product_id, photo_id):
    photo = db.session.get(ProductPhoto, photo_id)
    if not photo or photo.product_id != product_id:
        raise ApiError('Фото не знайдено.', 404)
    return photo


@photo_api.get('/products/<int:product_id>/photos')
@require()
def list_photos(product_id):
    get(Product, product_id)
    rows = db.session.scalars(photo_query(product_id).order_by(ProductPhoto.primary.desc(), ProductPhoto.id))
    return jsonify(items=[row.public() for row in rows])


@photo_api.post('/products/<int:product_id>/photos')
@require('admin')
def upload_photo(product_id):
    request.max_content_length = MAX_UPLOAD + 64 * 1024
    upload = request.files.get('photo')
    if not upload:
        raise ApiError('Виберіть файл із фото.')
    original = upload.stream.read(MAX_UPLOAD + 1)
    if len(original) > MAX_UPLOAD:
        raise ApiError('Максимальний розмір фото — 5 МБ.', 413)
    label = text(request.form, 'label', 120, False)
    full, thumb = normalize(BytesIO(original))
    lock_writes()
    product = get(Product, product_id)
    if product.archived:
        raise ApiError('Архівований товар не можна редагувати.', 409)
    exists = db.session.scalars(photo_query(product_id).order_by(ProductPhoto.id).limit(MAX_IMAGES)).all()
    if len(exists) >= MAX_IMAGES:
        raise ApiError(f'Дозволено до {MAX_IMAGES} фотографій на товар.', 409)
    photo = ProductPhoto(product_id=product_id, label=label or product.name[:120],
                         primary=not exists, jpeg=full, thumbnail=thumb)
    db.session.add(photo)
    db.session.commit()
    return jsonify(photo.public()), 201


@photo_api.get('/products/<int:product_id>/photos/<int:photo_id>')
@require()
def view_photo(product_id, photo_id):
    photo = photo_for(product_id, photo_id)
    data = photo.thumbnail if request.args.get('size') == 'thumb' else photo.jpeg
    response = send_file(BytesIO(data), mimetype='image/jpeg', download_name='easystock-photo.jpg')
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@photo_api.put('/products/<int:product_id>/photos/<int:photo_id>/primary')
@require('admin')
def set_primary(product_id, photo_id):
    lock_writes()
    photo = photo_for(product_id, photo_id)
    if not photo.primary:
        previous = db.session.scalar(photo_query(product_id).where(ProductPhoto.primary.is_(True)))
        if previous:
            previous.primary = False
            db.session.flush()
        photo.primary = True
        db.session.commit()
    return jsonify(photo.public())


@photo_api.delete('/products/<int:product_id>/photos/<int:photo_id>')
@require('admin')
def delete_photo(product_id, photo_id):
    lock_writes()
    photo = photo_for(product_id, photo_id)
    promote = photo.primary
    db.session.delete(photo)
    db.session.flush()
    if promote:
        first = db.session.scalar(photo_query(product_id).order_by(ProductPhoto.id).limit(1))
        if first:
            first.primary = True
    db.session.commit()
    return jsonify(message='Фото видалено.')
