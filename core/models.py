from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db.models import Avg, Count, F, Q, ExpressionWrapper, fields
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver
from datetime import timedelta
from pathlib import Path
import logging
from PIL import Image, UnidentifiedImageError
from django.conf import settings
from .utils import get_storage_url
from io import BytesIO
from django.core.files import File

# Create your models here.

logger = logging.getLogger(__name__)

SLUG_TRANSLATION_TABLE = str.maketrans(
    {
        "ç": "c",
        "Ç": "C",
        "ğ": "g",
        "Ğ": "G",
        "ı": "i",
        "İ": "I",
        "ö": "o",
        "Ö": "O",
        "ş": "s",
        "Ş": "S",
        "ü": "u",
        "Ü": "U",
    }
)


def normalize_slug_source(value):
    return value.translate(SLUG_TRANSLATION_TABLE)


def generate_person_slug(instance):
    base_slug = slugify(normalize_slug_source(instance.name))[:230] or "person"
    slug = base_slug
    counter = 2

    while Person.objects.exclude(pk=instance.pk).filter(slug=slug).exists():
        suffix = f"-{counter}"
        slug = f"{base_slug[: 230 - len(suffix)]}{suffix}"
        counter += 1

    return slug

class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = 'categories'
        ordering = ['name']

    def __str__(self):
        return self.name

class PersonQuerySet(models.QuerySet):
    """Person görünürlüğünü tek yerde tanımlar.

    Bir profilin herkese açık olması için iki koşul birlikte sağlanmalıdır:
    moderasyon tarafından gizlenmemiş olmak (is_hidden) ve yayın onayından
    geçmiş olmak (publication_status). Onay adımı, sıradan bireylerin
    denetimsiz şekilde yayına girmesini engellemek için vardır.
    """

    def visible(self):
        return self.filter(is_hidden=False, publication_status=Person.PUBLICATION_PUBLISHED)

    def pending_review(self):
        return self.filter(publication_status=Person.PUBLICATION_PENDING)


class Person(models.Model):
    PUBLICATION_PENDING = "pending"
    PUBLICATION_PUBLISHED = "published"
    PUBLICATION_REJECTED = "rejected"

    PUBLICATION_STATUS_CHOICES = [
        (PUBLICATION_PENDING, "Pending review"),
        (PUBLICATION_PUBLISHED, "Published"),
        (PUBLICATION_REJECTED, "Rejected"),
    ]

    objects = PersonQuerySet.as_manager()

    name = models.CharField(max_length=200, db_index=True)
    slug = models.SlugField(max_length=230, unique=True, db_index=True, blank=True)
    description = models.TextField()
    image = models.ImageField(upload_to='person_images/', blank=True, null=True)
    wikipedia_url = models.URLField(blank=True)
    image_attribution_url = models.URLField(blank=True)
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, related_name='persons')
    tags = models.CharField(max_length=500, blank=True, help_text="Comma-separated tags")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    is_hidden = models.BooleanField(default=False, db_index=True)
    hidden_at = models.DateTimeField(null=True, blank=True)
    hidden_reason = models.CharField(max_length=255, blank=True)
    ratings_count_cached = models.PositiveIntegerField(default=0, db_index=True)
    ratings_average_cached = models.FloatField(default=0.0, db_index=True)

    # --- Yayın onayı ve kamu figürü kapsamı ---
    # Platformun hukuki savunulabilirliği, yalnızca kamusal rolü olan kişilerin
    # ve yalnızca o rolle ilgili değerlendirmelerin yayınlanmasına dayanır.
    # Sıradan bireylerin denetimsiz eklenmesi kişilik hakları ihlali riskidir.
    publication_status = models.CharField(
        max_length=16,
        choices=PUBLICATION_STATUS_CHOICES,
        default=PUBLICATION_PENDING,
        db_index=True,
    )
    is_public_figure = models.BooleanField(
        default=False,
        help_text="Kişi kamusal bir rol taşıyor mu (siyasetçi, sanatçı, üst düzey yönetici vb.)",
    )
    public_figure_basis = models.CharField(
        max_length=255,
        blank=True,
        help_text="Kamu figürü sayılma gerekçesi ve varsa kaynak.",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_persons",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    def average_rating(self):
        return self.ratings_average_cached or 0.0

    def total_ratings(self):
        return self.ratings_count_cached

    def get_tags_list(self):
        return [tag.strip() for tag in self.tags.split(',') if tag.strip()]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_person_slug(self)
        super().save(*args, **kwargs)

    def refresh_rating_metrics(self, save=True):
        aggregates = self.ratings.aggregate(
            average=Avg('score'),
            count=Count('id'),
        )
        self.ratings_average_cached = float(aggregates["average"] or 0.0)
        self.ratings_count_cached = aggregates["count"] or 0
        if save:
            self.save(update_fields=["ratings_average_cached", "ratings_count_cached"])

    def get_rating_distribution(self):
        distribution = self.ratings.values('score').annotate(
            count=Count('id')
        ).order_by('score')
        
        total = self.total_ratings()
        if total > 0:
            return {
                item['score']: {
                    'count': item['count'],
                    'percentage': (item['count'] / total) * 100
                }
                for item in distribution
            }
        return {}

    def get_rating_trend(self, days=30):
        start_date = timezone.now() - timedelta(days=days)
        ratings = self.ratings.filter(
            created_at__gte=start_date
        ).values('created_at__date').annotate(
            avg_score=Avg('score'),
            count=Count('id')
        ).order_by('created_at__date')
        return list(ratings)

    def get_demographics(self):
        return {
            'age_groups': self.ratings.exclude(
                user__profile__birth_date__isnull=True
            ).annotate(
                age=ExpressionWrapper(
                    (timezone.now().date() - F('user__profile__birth_date')),
                    output_field=fields.DurationField()
                )
            ).values('age').annotate(
                count=Count('id'),
                avg_rating=Avg('score')
            ),
            'locations': self.ratings.exclude(
                user__profile__location=''
            ).values(
                'user__profile__location'
            ).annotate(
                count=Count('id'),
                avg_rating=Avg('score')
            ).order_by('-count')[:10]
        }

    def get_similar_persons(self, limit=5):
        """Find similar persons based on common raters and ratings"""
        person_ratings = self.ratings.values_list('user_id', 'score')
        person_raters = set(uid for uid, _ in person_ratings)

        if not person_raters:
            return Person.objects.none()

        # Get persons rated by the same users
        similar_persons = Person.objects.exclude(pk=self.pk).filter(
            ratings__user_id__in=person_raters
        ).annotate(
            common_raters=Count('ratings__user_id', filter=Q(ratings__user_id__in=person_raters)),
            avg_rating=Avg('ratings__score')
        ).filter(
            common_raters__gt=0
        ).order_by('-common_raters', '-avg_rating')[:limit]
        
        return similar_persons

    def get_stats_summary(self):
        """Get a comprehensive statistics summary"""
        return {
            'total_ratings': self.total_ratings(),
            'average_rating': self.average_rating(),
            'total_favorites': self.favorited_by.count(),
            'total_collections': self.collections.filter(is_public=True).count(),
            'recent_activity': {
                'ratings': self.ratings.select_related('user').order_by('-created_at')[:5],
                'comments': self.comments.select_related('user').order_by('-created_at')[:5],
                'collections': self.collections.filter(is_public=True).select_related('created_by').order_by('-created_at')[:5]
            }
        }

    def get_image_url(self):
        if not self.image:
            return None

        cached_url = getattr(self, "_cached_image_url", None)
        if cached_url is None:
            cached_url = get_storage_url(self.image.name)
            self._cached_image_url = cached_url
        return cached_url

    def hide(self, reason):
        self.is_hidden = True
        self.hidden_reason = reason
        self.hidden_at = timezone.now()
        self.save(update_fields=["is_hidden", "hidden_reason", "hidden_at"])

    def unhide(self):
        self.is_hidden = False
        self.hidden_reason = ""
        self.hidden_at = None
        self.save(update_fields=["is_hidden", "hidden_reason", "hidden_at"])

    # --- Yayın onayı ---

    @property
    def is_published(self):
        return self.publication_status == self.PUBLICATION_PUBLISHED

    @property
    def is_pending_review(self):
        return self.publication_status == self.PUBLICATION_PENDING

    def is_visible_to(self, user):
        """Profili bu kullanıcı görebilir mi?

        Herkese açık: yayınlanmış ve gizlenmemiş olanlar. Personel her şeyi
        görür. Gönderen kişi, onay bekleyen kendi gönderimini görebilir —
        aksi halde gönderdiği şeyin durumunu takip edemez.
        """
        if self.is_published and not self.is_hidden:
            return True
        if user is not None and getattr(user, "is_authenticated", False):
            if user.is_staff:
                return True
            if self.created_by_id and self.created_by_id == user.pk and not self.is_hidden:
                return True
        return False

    def approve(self, actor, note="", public_figure_basis=None):
        self.publication_status = self.PUBLICATION_PUBLISHED
        self.is_public_figure = True
        if public_figure_basis is not None:
            self.public_figure_basis = public_figure_basis
        self.reviewed_by = actor
        self.reviewed_at = timezone.now()
        self.review_note = note
        self.save(update_fields=[
            "publication_status", "is_public_figure", "public_figure_basis",
            "reviewed_by", "reviewed_at", "review_note",
        ])

    def reject(self, actor, reason=""):
        self.publication_status = self.PUBLICATION_REJECTED
        self.reviewed_by = actor
        self.reviewed_at = timezone.now()
        self.review_note = reason
        self.save(update_fields=[
            "publication_status", "reviewed_by", "reviewed_at", "review_note",
        ])

    def get_absolute_url(self):
        return reverse("person_detail", kwargs={"slug": self.slug})

    def __str__(self):
        return self.name

@receiver(post_delete, sender=Person)
def delete_image_file(sender, instance, **kwargs):
    if instance.image:
        instance.image.delete(False)

def compress_image(image):
    """Compress the image while maintaining aspect ratio and quality"""
    if not image:
        return None

    file_name = getattr(image, "name", "<uploaded-file>")
    max_pixels = getattr(settings, "PERSONMETER_MAX_IMAGE_PIXELS", 25_000_000)

    if hasattr(image, "seek"):
        image.seek(0)

    try:
        with Image.open(image) as opened_image:
            if opened_image.width * opened_image.height > max_pixels:
                logger.warning(
                    "Skipping compression for oversized image dimensions (%s px): %s",
                    max_pixels,
                    file_name,
                )
                if hasattr(image, "seek"):
                    image.seek(0)
                return image

            if opened_image.mode != "RGB":
                img = opened_image.convert("RGB")
            else:
                img = opened_image.copy()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        logger.warning("Skipping compression for invalid image upload: %s", file_name)
        if hasattr(image, "seek"):
            image.seek(0)
        return image
    except Exception:
        logger.exception("Unexpected image open error for file: %s", file_name)
        if hasattr(image, "seek"):
            image.seek(0)
        return image

    try:
        img.thumbnail((800, 800), Image.Resampling.LANCZOS)

        output = BytesIO()
        img.save(output, format="JPEG", quality=85, optimize=True)
        output.seek(0)

        base_name = Path(file_name).stem
        return File(output, name=f"{base_name}.jpg")
    except (OSError, ValueError):
        logger.warning("Skipping compression for problematic image: %s", file_name)
        if hasattr(image, "seek"):
            image.seek(0)
        return image
    except Exception:
        logger.exception("Unexpected image compression error for file: %s", file_name)
        if hasattr(image, "seek"):
            image.seek(0)
        return image

@receiver(pre_save, sender=Person)
def delete_old_image(sender, instance, **kwargs):
    instance.__dict__.pop("_cached_image_url", None)

    image_changed = not instance.pk
    if instance.pk:  # Only for existing objects
        try:
            old_instance = Person.objects.get(pk=instance.pk)
            if old_instance.image and old_instance.image != instance.image:
                old_instance.image.delete(False)
                image_changed = True
            elif old_instance.image != instance.image:
                image_changed = True
        except Person.DoesNotExist:
            image_changed = True
    
    # Only process a newly assigned upload. Existing files must not be
    # recompressed whenever unrelated Person fields are saved.
    if image_changed and instance.image and not getattr(instance.image, "_committed", False):
        instance.image = compress_image(instance.image)

class Rating(models.Model):
    person = models.ForeignKey(Person, related_name='ratings', on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    score = models.IntegerField(validators=[MinValueValidator(1), MaxValueValidator(10)])
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ['person', 'user']

    def __str__(self):
        return f"{self.user.username}'s rating for {self.person.name}"


@receiver(post_save, sender=Rating)
def refresh_person_rating_metrics_on_save(sender, instance, **kwargs):
    instance.person.refresh_rating_metrics()


@receiver(post_delete, sender=Rating)
def refresh_person_rating_metrics_on_delete(sender, instance, **kwargs):
    instance.person.refresh_rating_metrics()

class Comment(models.Model):
    person = models.ForeignKey(Person, related_name='comments', on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_hidden = models.BooleanField(default=False)
    hidden_at = models.DateTimeField(null=True, blank=True)
    hidden_reason = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"Comment by {self.user.username} on {self.person.name}"

    def hide(self, reason):
        self.is_hidden = True
        self.hidden_reason = reason
        self.hidden_at = timezone.now()
        self.save(update_fields=["is_hidden", "hidden_reason", "hidden_at"])

    def unhide(self):
        self.is_hidden = False
        self.hidden_reason = ""
        self.hidden_at = None
        self.save(update_fields=["is_hidden", "hidden_reason", "hidden_at"])


class Report(models.Model):
    REASON_SPAM = "spam"
    REASON_HARASSMENT = "harassment"
    REASON_HATE = "hate_speech"
    REASON_VIOLENCE = "violence"
    REASON_MISINFORMATION = "misinformation"
    REASON_OTHER = "other"

    REASON_CHOICES = [
        (REASON_SPAM, "Spam or scam"),
        (REASON_HARASSMENT, "Harassment"),
        (REASON_HATE, "Hate speech"),
        (REASON_VIOLENCE, "Violence or threat"),
        (REASON_MISINFORMATION, "Misinformation"),
        (REASON_OTHER, "Other"),
    ]

    STATUS_PENDING = "pending"
    STATUS_REVIEWED = "reviewed"
    STATUS_DISMISSED = "dismissed"
    STATUS_ACTIONED = "actioned"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_REVIEWED, "Reviewed"),
        (STATUS_DISMISSED, "Dismissed"),
        (STATUS_ACTIONED, "Actioned"),
    ]

    reporter = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="submitted_reports",
    )
    person = models.ForeignKey(
        Person,
        on_delete=models.CASCADE,
        related_name="reports",
        null=True,
        blank=True,
    )
    comment = models.ForeignKey(
        Comment,
        on_delete=models.CASCADE,
        related_name="reports",
        null=True,
        blank=True,
    )
    reason = models.CharField(max_length=32, choices=REASON_CHOICES)
    details = models.TextField(blank=True)
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_reports",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    resolution_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                check=(
                    (Q(person__isnull=False) & Q(comment__isnull=True))
                    | (Q(person__isnull=True) & Q(comment__isnull=False))
                ),
                name="report_single_target",
            ),
            models.UniqueConstraint(
                fields=["reporter", "person"],
                condition=Q(person__isnull=False),
                name="unique_person_report_per_user",
            ),
            models.UniqueConstraint(
                fields=["reporter", "comment"],
                condition=Q(comment__isnull=False),
                name="unique_comment_report_per_user",
            ),
        ]

    @property
    def target_type(self):
        return "comment" if self.comment_id else "person"

    @property
    def target_display(self):
        if self.comment_id:
            return f"Comment #{self.comment_id}"
        if self.person_id:
            return self.person.name
        return "-"

    def clean(self):
        if bool(self.person_id) == bool(self.comment_id):
            raise ValidationError("Report must target either a person or a comment.")

    def __str__(self):
        return f"Report #{self.pk} by {self.reporter.username}"


class ModerationLog(models.Model):
    ACTION_REPORT_STATUS_CHANGED = "report_status_changed"
    ACTION_TARGET_AUTO_HIDDEN = "target_auto_hidden"
    ACTION_TARGET_UNHIDDEN = "target_unhidden"
    ACTION_TARGET_HIDDEN_ACTIONED = "target_hidden_actioned"
    ACTION_SANCTION_WARN = "sanction_warn"
    ACTION_SANCTION_MUTE = "sanction_mute"
    ACTION_SANCTION_SUSPEND = "sanction_suspend"
    ACTION_SANCTION_BAN = "sanction_ban"
    ACTION_PERSON_APPROVED = "person_approved"
    ACTION_PERSON_REJECTED = "person_rejected"
    ACTION_REMOVAL_REQUESTED = "removal_requested"
    ACTION_REMOVAL_GRANTED = "removal_granted"
    ACTION_REMOVAL_DECLINED = "removal_declined"

    ACTION_CHOICES = [
        (ACTION_REPORT_STATUS_CHANGED, "Report status changed"),
        (ACTION_TARGET_AUTO_HIDDEN, "Target auto hidden"),
        (ACTION_TARGET_UNHIDDEN, "Target unhidden"),
        (ACTION_TARGET_HIDDEN_ACTIONED, "Target hidden by moderation"),
        (ACTION_SANCTION_WARN, "User warned"),
        (ACTION_SANCTION_MUTE, "User muted"),
        (ACTION_SANCTION_SUSPEND, "User suspended"),
        (ACTION_SANCTION_BAN, "User banned"),
        (ACTION_PERSON_APPROVED, "Person approved for publication"),
        (ACTION_PERSON_REJECTED, "Person rejected"),
        (ACTION_REMOVAL_REQUESTED, "Removal requested by data subject"),
        (ACTION_REMOVAL_GRANTED, "Removal request granted"),
        (ACTION_REMOVAL_DECLINED, "Removal request declined"),
    ]

    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="moderation_logs",
    )
    action = models.CharField(max_length=64, choices=ACTION_CHOICES)
    report = models.ForeignKey(
        Report,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="logs",
    )
    person = models.ForeignKey(
        Person,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="moderation_logs",
    )
    comment = models.ForeignKey(
        Comment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="moderation_logs",
    )
    target_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="moderation_actions_received",
    )
    details = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["action", "created_at"]),
        ]

    def __str__(self):
        return f"{self.action} #{self.pk}"


class RemovalRequest(models.Model):
    """Profili yayınlanan kişinin kendisinin kaldırma/itiraz başvurusu.

    KVKK kapsamında veri sahibinin başvuru hakkı vardır ve platformun bu
    başvuruyu alacak, kayıt altına alacak ve süresi içinde cevaplayacak bir
    kanalı bulunmak zorundadır. Başvuru giriş yapmayı gerektirmez — kişinin
    sitede hesabı olmayabilir.
    """

    TYPE_REMOVAL = "removal"
    TYPE_CORRECTION = "correction"
    TYPE_REPLY = "reply"

    TYPE_CHOICES = [
        (TYPE_REMOVAL, "Profilin kaldırılması"),
        (TYPE_CORRECTION, "Yanlış bilginin düzeltilmesi"),
        (TYPE_REPLY, "Cevap hakkı"),
    ]

    STATUS_PENDING = "pending"
    STATUS_GRANTED = "granted"
    STATUS_DECLINED = "declined"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_GRANTED, "Granted"),
        (STATUS_DECLINED, "Declined"),
    ]

    person = models.ForeignKey(
        Person,
        on_delete=models.CASCADE,
        related_name="removal_requests",
    )
    request_type = models.CharField(max_length=16, choices=TYPE_CHOICES, default=TYPE_REMOVAL)
    claimant_name = models.CharField(max_length=200)
    claimant_email = models.EmailField()
    statement = models.TextField(help_text="Başvuru gerekçesi.")
    # Kimlik doğrulaması bilinçli olarak dosya yüklemeden yürütülür: kimlik
    # belgesi toplamak, korunması gereken yeni bir kişisel veri yığını yaratır.
    identity_note = models.TextField(
        blank=True,
        help_text="Başvuranın kişinin kendisi olduğunu gösteren doğrulanabilir bağlantı/açıklama.",
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    handled_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="handled_removal_requests",
    )
    handled_at = models.DateTimeField(null=True, blank=True)
    resolution_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
        ]

    def __str__(self):
        return f"RemovalRequest #{self.pk} for {self.person.name}"

    def grant(self, actor, notes=""):
        """Talebi kabul et: profil derhal görünürlükten çıkarılır."""
        self.status = self.STATUS_GRANTED
        self.handled_by = actor
        self.handled_at = timezone.now()
        self.resolution_notes = notes
        self.save(update_fields=["status", "handled_by", "handled_at", "resolution_notes"])
        self.person.hide("Removed on data subject request")

    def decline(self, actor, notes=""):
        self.status = self.STATUS_DECLINED
        self.handled_by = actor
        self.handled_at = timezone.now()
        self.resolution_notes = notes
        self.save(update_fields=["status", "handled_by", "handled_at", "resolution_notes"])


class UserProfile(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_WARNED = "warned"
    STATUS_MUTED = "muted"
    STATUS_SUSPENDED = "suspended"
    STATUS_BANNED = "banned"

    MODERATION_STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_WARNED, "Warned"),
        (STATUS_MUTED, "Muted"),
        (STATUS_SUSPENDED, "Suspended"),
        (STATUS_BANNED, "Banned"),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    bio = models.TextField(max_length=500, blank=True)
    location = models.CharField(max_length=100, blank=True)
    birth_date = models.DateField(null=True, blank=True)
    favorite_persons = models.ManyToManyField(Person, through='Favorite', related_name='favorited_by')
    moderation_status = models.CharField(
        max_length=16,
        choices=MODERATION_STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )
    warning_count = models.PositiveIntegerField(default=0)
    strike_count = models.PositiveIntegerField(default=0)
    muted_until = models.DateTimeField(null=True, blank=True)
    suspended_until = models.DateTimeField(null=True, blank=True)
    banned_at = models.DateTimeField(null=True, blank=True)
    moderation_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username}'s profile"

    def total_ratings(self):
        return self.user.rating_set.count()

    def recent_ratings(self):
        return self.user.rating_set.order_by('-created_at')[:5]

    def recent_comments(self):
        return self.user.comment_set.order_by('-created_at')[:5]

    def normalize_moderation_state(self):
        now = timezone.now()
        changed = False

        if self.moderation_status == self.STATUS_MUTED and self.muted_until and self.muted_until <= now:
            self.moderation_status = self.STATUS_ACTIVE
            self.muted_until = None
            changed = True

        if self.moderation_status == self.STATUS_SUSPENDED and self.suspended_until and self.suspended_until <= now:
            self.moderation_status = self.STATUS_ACTIVE
            self.suspended_until = None
            changed = True

        if changed:
            self.save(update_fields=["moderation_status", "muted_until", "suspended_until"])

    def is_banned(self):
        return self.moderation_status == self.STATUS_BANNED

    def is_suspended(self):
        self.normalize_moderation_state()
        return self.moderation_status == self.STATUS_SUSPENDED

    def is_muted(self):
        self.normalize_moderation_state()
        return self.moderation_status == self.STATUS_MUTED

class Favorite(models.Model):
    user_profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    person = models.ForeignKey(Person, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['user_profile', 'person']
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user_profile.user.username}'s favorite: {self.person.name}"

class Collection(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField()
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='collections')
    persons = models.ManyToManyField(Person, through='CollectionItem', related_name='collections')
    is_public = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def total_items(self):
        return self.persons.count()

    def total_ratings(self):
        return Rating.objects.filter(person__in=self.persons.all()).count()

    def average_rating(self):
        return Rating.objects.filter(person__in=self.persons.all()).aggregate(Avg('score'))['score__avg'] or 0.0

class CollectionItem(models.Model):
    collection = models.ForeignKey(Collection, on_delete=models.CASCADE)
    person = models.ForeignKey(Person, on_delete=models.CASCADE)
    notes = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', 'created_at']
        unique_together = ['collection', 'person']

    def __str__(self):
        return f"{self.person.name} in {self.collection.title}"
