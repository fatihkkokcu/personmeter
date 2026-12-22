from io import BytesIO

from django.contrib.auth.models import User
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import Category, Person


def make_upload(name='photo.png', mode='RGB', color=0, size=(1200, 600)):
    buffer = BytesIO()
    Image.new(mode, size, color).save(buffer, format='PNG')
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/png')


# Keep uploads in memory so the tests never talk to S3
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class PersonImageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('owner', password='pass12345')
        self.category = Category.objects.create(name='Scientists')
        self.client.force_login(self.user)

    def create_person(self, image):
        return Person.objects.create(
            name='Ada Lovelace',
            description='Mathematician',
            category=self.category,
            created_by=self.user,
            image=image,
        )

    def edit_person(self, person, **data):
        response = self.client.post(reverse('person_edit', args=[person.pk]), {
            'name': person.name,
            'description': person.description,
            'category': self.category.pk,
            'tags': '',
            **data,
        })
        self.assertRedirects(
            response,
            reverse('person_detail', args=[person.pk]),
            fetch_redirect_response=False,
        )
        person.refresh_from_db()

    def test_editing_text_leaves_the_image_alone(self):
        person = self.create_person(make_upload())
        name = person.image.name
        with default_storage.open(name) as f:
            content = f.read()

        # The image path used to grow on every save and hit max_length on the 6th edit
        for i in range(6):
            self.edit_person(person, description=f'Edit {i}')

        self.assertEqual(person.description, 'Edit 5')
        self.assertEqual(person.image.name, name)
        with default_storage.open(name) as f:
            self.assertEqual(f.read(), content)
        self.assertEqual(default_storage.listdir('person_images'), ([], ['photo.png']))

    def test_new_upload_is_compressed_and_replaces_the_old_file(self):
        person = self.create_person(make_upload('old.png'))
        self.edit_person(person, image=make_upload('new.png'))

        self.assertEqual(person.image.name, 'person_images/new.png')
        self.assertFalse(default_storage.exists('person_images/old.png'))
        with default_storage.open(person.image.name) as f, Image.open(f) as img:
            self.assertEqual(img.format, 'JPEG')
            self.assertEqual(img.size, (800, 400))

    def test_png_color_modes_can_be_uploaded(self):
        for mode in ['RGB', 'RGBA', 'P', 'LA', 'L']:
            with self.subTest(mode=mode):
                person = self.create_person(make_upload(f'{mode}.png', mode=mode))
                with default_storage.open(person.image.name) as f, Image.open(f) as img:
                    self.assertEqual(img.format, 'JPEG')
