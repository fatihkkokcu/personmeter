import hashlib
import json
import time
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from PIL import Image, ImageOps, UnidentifiedImageError

from core.models import Category, Person


WIKIPEDIA_API_URL = "https://{language}.wikipedia.org/w/api.php"
USER_AGENT = "PersonmeterLocalSeeder/1.1 (local educational Django project; Wikimedia portrait import)"

CELEBRITY_GROUPS = {
    "Actors": [
        ("Leonardo DiCaprio", "Leonardo DiCaprio"),
        ("Scarlett Johansson", "Scarlett Johansson"),
        ("Zendaya", "Zendaya"),
        ("Tom Hanks", "Tom Hanks"),
        ("Keanu Reeves", "Keanu Reeves"),
        ("Emma Stone", "Emma Stone"),
        ("Ryan Gosling", "Ryan Gosling"),
        ("Angelina Jolie", "Angelina Jolie"),
        ("Şah Rukh Khan", "Shah Rukh Khan"),
        ("Priyanka Chopra", "Priyanka Chopra"),
        ("Kıvanç Tatlıtuğ", "Kıvanç Tatlıtuğ"),
        ("Aras Bulut İynemli", "Aras Bulut İynemli"),
        ("Hande Erçel", "Hande Erçel"),
        ("Serenay Sarıkaya", "Serenay Sarıkaya"),
        ("Demet Özdemir", "Demet Özdemir"),
        ("Kenan İmirzalıoğlu", "Kenan İmirzalıoğlu"),
        ("Brad Pitt", "Brad Pitt"),
        ("Meryl Streep", "Meryl Streep"),
        ("Denzel Washington", "Denzel Washington"),
        ("Natalie Portman", "Natalie Portman"),
        ("Robert Downey Jr.", "Robert Downey Jr."),
        ("Chris Hemsworth", "Chris Hemsworth"),
        ("Margot Robbie", "Margot Robbie"),
        ("Timothée Chalamet", "Timothée Chalamet"),
        ("Anne Hathaway", "Anne Hathaway"),
        ("Morgan Freeman", "Morgan Freeman"),
        ("Jackie Chan", "Jackie Chan"),
        ("Aamir Khan", "Aamir Khan"),
        ("Emma Watson", "Emma Watson"),
    ],
    "Musicians": [
        ("Taylor Swift", "Taylor Swift"),
        ("Beyonce", "Beyoncé"),
        ("The Weeknd", "The Weeknd"),
        ("Drake", "Drake (musician)"),
        ("Dua Lipa", "Dua Lipa"),
        ("Adele", "Adele"),
        ("Ed Sheeran", "Ed Sheeran"),
        ("Bad Bunny", "Bad Bunny"),
        ("Tarkan", "Tarkan (singer)"),
        ("Barış Manço", "Barış Manço"),
        ("Hadise", "Hadise"),
        ("Ajda Pekkan", "Ajda Pekkan"),
        ("Edis", "Edis (singer)"),
        ("Mert Demir", "Mert Demir"),
        ("Ezhel", "Ezhel"),
        ("Ariana Grande", "Ariana Grande"),
        ("Billie Eilish", "Billie Eilish"),
        ("Bruno Mars", "Bruno Mars"),
        ("Lady Gaga", "Lady Gaga"),
        ("Justin Bieber", "Justin Bieber"),
        ("Shakira", "Shakira"),
        ("Eminem", "Eminem"),
        ("Jay-Z", "Jay-Z"),
        ("Selena Gomez", "Selena Gomez"),
        ("Harry Styles", "Harry Styles"),
        ("SZA", "SZA"),
        ("Jungkook", "Jungkook"),
    ],
    "Athletes": [
        ("Lionel Messi", "Lionel Messi"),
        ("Cristiano Ronaldo", "Cristiano Ronaldo"),
        ("Serena Williams", "Serena Williams"),
        ("LeBron James", "LeBron James"),
        ("Novak Djokovic", "Novak Djokovic"),
        ("Roger Federer", "Roger Federer"),
        ("Kylian Mbappé", "Kylian Mbappé"),
        ("Michael Jordan", "Michael Jordan"),
        ("Arda Güler", "Arda Güler"),
        ("Hakan Çalhanoğlu", "Hakan Çalhanoğlu"),
        ("Mete Gazoz", "Mete Gazoz"),
        ("Neymar", "Neymar"),
        ("Stephen Curry", "Stephen Curry"),
        ("Usain Bolt", "Usain Bolt"),
        ("Simone Biles", "Simone Biles"),
        ("Lewis Hamilton", "Lewis Hamilton"),
        ("Max Verstappen", "Max Verstappen"),
        ("Tiger Woods", "Tiger Woods"),
        ("Rafael Nadal", "Rafael Nadal"),
        ("Naomi Osaka", "Naomi Osaka"),
        ("Virat Kohli", "Virat Kohli"),
        ("Sachin Tendulkar", "Sachin Tendulkar"),
    ],
    "Public Figures": [
        ("Elon Musk", "Elon Musk"),
        ("Bill Gates", "Bill Gates"),
        ("Oprah Winfrey", "Oprah Winfrey"),
        ("Kim Kardashian", "Kim Kardashian"),
        ("David Beckham", "David Beckham"),
        ("Rihanna", "Rihanna"),
        ("Cem Yılmaz", "Cem Yılmaz"),
        ("Haluk Levent", "Haluk Levent"),
        ("Acun Ilıcalı", "Acun Ilıcalı"),
        ("Jeff Bezos", "Jeff Bezos"),
        ("Mark Zuckerberg", "Mark Zuckerberg"),
        ("Malala Yousafzai", "Malala Yousafzai"),
        ("Greta Thunberg", "Greta Thunberg"),
        ("Gordon Ramsay", "Gordon Ramsay"),
        ("Trevor Noah", "Trevor Noah"),
    ],
    "Creators": [
        ("MrBeast", "MrBeast"),
        ("PewDiePie", "PewDiePie"),
        ("Khaby Lame", "Khaby Lame"),
        ("Marques Brownlee", "Marques Brownlee"),
        ("Charli D'Amelio", "Charli D'Amelio"),
        ("Pokimane", "Pokimane"),
        ("IShowSpeed", "IShowSpeed"),
    ],
}

CELEBRITIES = [
    {
        "name": name,
        "wiki_title": wiki_title,
        "wiki_language": "it" if name == "Mert Demir" else "en",
        "category": category,
    }
    for category, people in CELEBRITY_GROUPS.items()
    for name, wiki_title in people
]


class Command(BaseCommand):
    help = "Create 100 international celebrity profiles with Wikipedia biographies and photos."

    def add_arguments(self, parser):
        parser.add_argument(
            "--refresh",
            action="store_true",
            help="Redownload images that were previously imported from Wikipedia.",
        )
        parser.add_argument(
            "--without-images",
            action="store_true",
            help="Only update profiles and source URLs; do not download photos.",
        )

    def handle(self, *args, **options):
        if len(CELEBRITIES) != 100:
            raise CommandError(f"Celebrity catalog must contain 100 entries, found {len(CELEBRITIES)}.")

        metadata = self._fetch_metadata(CELEBRITIES)
        curator = self._get_curator()
        categories = {
            name: Category.objects.get_or_create(
                name=name,
                defaults={"description": f"Notable {name.lower()} from around the world."},
            )[0]
            for name in CELEBRITY_GROUPS
        }

        created_count = 0
        updated_count = 0
        image_count = 0
        missing_images = []

        for index, spec in enumerate(CELEBRITIES, start=1):
            page = metadata.get((spec["wiki_language"], spec["wiki_title"]))
            if not page:
                self.stderr.write(self.style.WARNING(f"Wikipedia page not found: {spec['wiki_title']}"))
                continue

            description = (page.get("extract") or "").strip()
            wikipedia_url = page.get("fullurl") or ""
            page_image = page.get("pageimage") or ""
            attribution_url = (
                self._attribution_url(page_image, spec["wiki_language"])
                if page_image
                else wikipedia_url
            )
            person, created = Person.objects.get_or_create(
                name=spec["name"],
                defaults={
                    "description": description or f"Internationally known {spec['category'].lower()[:-1]}.",
                    "category": categories[spec["category"]],
                    "tags": f"international,celebrity,{spec['category'].lower().replace(' ', '-')}",
                    "created_by": curator,
                },
            )
            created_count += int(created)

            person.description = description or person.description
            person.category = categories[spec["category"]]
            person.wikipedia_url = wikipedia_url
            person.image_attribution_url = attribution_url
            if not person.tags:
                person.tags = f"international,celebrity,{spec['category'].lower().replace(' ', '-')}"

            image_url = (page.get("thumbnail") or {}).get("source")
            current_name = person.image.name if person.image else ""
            has_generated_image = "seed_portrait_" in current_name
            should_download = (
                not options["without_images"]
                and image_url
                and (options["refresh"] or not current_name or has_generated_image)
            )

            if should_download:
                try:
                    image_content = self._download_and_normalize_image(image_url)
                    if person.image:
                        person.image.delete(save=False)
                    person.image.save(
                        self._image_filename(spec["name"]),
                        ContentFile(image_content),
                        save=False,
                    )
                    image_count += 1
                    time.sleep(0.75)
                except (HTTPError, URLError, OSError, UnidentifiedImageError) as exc:
                    missing_images.append(spec["name"])
                    self.stderr.write(self.style.WARNING(f"Photo failed for {spec['name']}: {exc}"))
            elif not image_url:
                missing_images.append(spec["name"])

            person.save()
            updated_count += 1
            self.stdout.write(f"[{index:03d}/100] {person.name}")

        self.stdout.write(self.style.SUCCESS("Wikipedia celebrity catalog is ready."))
        self.stdout.write(f"People created: {created_count}")
        self.stdout.write(f"People updated: {updated_count}")
        self.stdout.write(f"Photos downloaded: {image_count}")
        if missing_images:
            self.stdout.write(self.style.WARNING("Missing photos: " + ", ".join(sorted(set(missing_images)))))

    def _get_curator(self):
        curator, created = User.objects.get_or_create(
            username="wikipedia_curator",
            defaults={"email": "wikipedia-curator@example.com"},
        )
        if created:
            curator.set_unusable_password()
            curator.save(update_fields=["password"])
        return curator

    def _fetch_metadata(self, specs):
        result = {}
        languages = sorted({spec["wiki_language"] for spec in specs})
        for language in languages:
            language_specs = [spec for spec in specs if spec["wiki_language"] == language]
            for offset in range(0, len(language_specs), 20):
                batch = language_specs[offset : offset + 20]
                params = {
                    "action": "query",
                    "format": "json",
                    "formatversion": "2",
                    "redirects": "1",
                    "maxlag": "5",
                    "prop": "pageimages|extracts|info",
                    "inprop": "url",
                    "piprop": "name|thumbnail",
                    "pithumbsize": "900",
                    "exintro": "1",
                    "explaintext": "1",
                    "exsentences": "2",
                    "titles": "|".join(item["wiki_title"] for item in batch),
                }
                api_url = WIKIPEDIA_API_URL.format(language=language)
                payload = json.loads(self._request_bytes(f"{api_url}?{urlencode(params)}"))
                query = payload.get("query", {})
                aliases = {
                    item["from"]: item["to"]
                    for key in ("normalized", "redirects")
                    for item in query.get(key, [])
                }
                pages = {
                    page.get("title", "").casefold(): page
                    for page in query.get("pages", [])
                    if not page.get("missing")
                }
                for spec in batch:
                    title = spec["wiki_title"]
                    seen = set()
                    while title in aliases and title not in seen:
                        seen.add(title)
                        title = aliases[title]
                    page = pages.get(title.casefold())
                    if page:
                        result[(language, spec["wiki_title"])] = page
                time.sleep(0.25)
        return result

    def _request_bytes(self, url):
        request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json,image/*"})
        last_error = None
        for attempt in range(4):
            try:
                with urlopen(request, timeout=30) as response:
                    return response.read()
            except (HTTPError, URLError) as exc:
                last_error = exc
                if attempt < 3:
                    retry_after = getattr(exc, "headers", {}).get("Retry-After") if isinstance(exc, HTTPError) else None
                    delay = float(retry_after) if retry_after and retry_after.isdigit() else 5.0 * (attempt + 1)
                    time.sleep(delay)
        raise last_error

    def _download_and_normalize_image(self, url):
        raw = self._request_bytes(url)
        with Image.open(BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((900, 900), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, format="JPEG", quality=88, optimize=True)
            return output.getvalue()

    def _image_filename(self, name):
        digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]
        return f"wikipedia_{digest}.jpg"

    def _attribution_url(self, page_image, language):
        encoded = quote(page_image.replace(" ", "_"), safe="()_-.,")
        return f"https://{language}.wikipedia.org/wiki/File:{encoded}"
