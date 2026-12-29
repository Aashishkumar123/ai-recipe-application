from django.conf import settings
from django.db import models
from django.utils import timezone
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
import secrets
import datetime


class UserManager(BaseUserManager):
	"""Custom user manager where email is the unique identifiers
	for authentication instead of usernames."""

	use_in_migrations = True

	def _create_user(self, email, password, **extra_fields):
		"""Create and save a User with the given email and password."""
		if not email:
			raise ValueError('The given email must be set')
		email = self.normalize_email(email)
		user = self.model(email=email, **extra_fields)
		if password:
			user.set_password(password)
		else:
			user.set_unusable_password()
		user.save(using=self._db)
		return user

	def create_user(self, email, password=None, **extra_fields):
		extra_fields.setdefault('is_staff', False)
		extra_fields.setdefault('is_superuser', False)
		return self._create_user(email, password, **extra_fields)

	def create_superuser(self, email, password, **extra_fields):
		extra_fields.setdefault('is_staff', True)
		extra_fields.setdefault('is_superuser', True)

		if extra_fields.get('is_staff') is not True:
			raise ValueError('Superuser must have is_staff=True.')
		if extra_fields.get('is_superuser') is not True:
			raise ValueError('Superuser must have is_superuser=True.')

		return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
	"""Custom User model that uses email as the unique identifier and
	does not include a username field."""

	SKILL_CHOICES = [('beginner', 'Beginner'), ('intermediate', 'Intermediate'), ('advanced', 'Advanced')]
	RETENTION_CHOICES = [(0, 'Never'), (30, '30 days'), (90, '90 days'), (365, '1 year')]

	email = models.EmailField('email address', unique=True)
	name = models.CharField('name', max_length=150, blank=True)
	profile_picture = models.ImageField(upload_to='avatars/', blank=True, null=True, default="avatars/default.png")
	dietary_restrictions = models.JSONField(default=list, blank=True)
	cuisine_preferences  = models.JSONField(default=list, blank=True)
	allergies            = models.JSONField(default=list, blank=True)   # keys of authentication.diet.ALLERGENS
	avoid_ingredients    = models.JSONField(default=list, blank=True)   # free text, e.g. ["coriander", "mushrooms"]
	cooking_skill        = models.CharField(max_length=20, choices=SKILL_CHOICES, default='intermediate')
	default_servings     = models.PositiveSmallIntegerField(default=2)
	notif_recipe_suggestions = models.BooleanField(default=True)
	notif_weekly_digest      = models.BooleanField(default=False)
	notif_tips_updates       = models.BooleanField(default=True)
	notif_expiry_reminders   = models.BooleanField(default=True)   # pantry items about to go off
	onboarded                = models.BooleanField(default=False)  # finished (or skipped) the welcome setup
	language                 = models.CharField(max_length=20, blank=True, default='')  # interface + AI language ("Hindi"…); '' = English. Kept so emails follow it too
	trial_started_at         = models.DateTimeField(default=timezone.now)   # Free plan = a trial from here (billing/plans.py)
	# When each scheduled notification was last sent (send_notifications runs daily, sends weekly)
	digest_sent_at      = models.DateTimeField(null=True, blank=True)
	suggestions_sent_at = models.DateTimeField(null=True, blank=True)
	tip_sent_at         = models.DateTimeField(null=True, blank=True)
	personalization_enabled  = models.BooleanField(default=True)
	history_retention_days   = models.PositiveSmallIntegerField(default=0, choices=RETENTION_CHOICES)  # 0 = keep forever
	chat_passcode            = models.CharField(max_length=128, blank=True, default='')  # hashed 4-digit code for locked chats; '' = none set
	is_staff = models.BooleanField(
		'staff status',
		default=False,
		help_text='Designates whether the user can log into this admin site.',
	)
	is_active = models.BooleanField(
		'active',
		default=True,
		help_text='Designates whether this user should be treated as active. '
				  'Unselect this instead of deleting accounts.',
	)
	date_joined = models.DateTimeField('date joined', default=timezone.now)

	objects = UserManager()

	EMAIL_FIELD = 'email'
	USERNAME_FIELD = 'email'
	REQUIRED_FIELDS = []

	class Meta:
		verbose_name = 'user'
		verbose_name_plural = 'users'


class Notification(models.Model):
    TYPE_CHOICES = [
        ('welcome',            'Welcome'),
        ('shared_chat_viewed', 'Shared Chat Viewed'),
        ('recipe_tip',         'Recipe Tip'),
        ('weekly_digest',      'Weekly Digest'),
        ('recipe_suggestions', 'Recipe Suggestions'),
        ('expiring',           'Use It Up'),
        ('announcement',       'Announcement'),
        ('system',             'System'),
    ]

    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
    type       = models.CharField(max_length=30, choices=TYPE_CHOICES, default='system')
    title      = models.CharField(max_length=255)
    body       = models.TextField(blank=True)
    link       = models.CharField(max_length=500, blank=True)
    is_read    = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes  = [models.Index(fields=['user', 'is_read', '-created_at'])]

    def __str__(self):
        return f"[{self.type}] {self.title} → {self.user.email}"


class EmailOTP(models.Model):
	"""A sign-in code sent to an email address.

	Codes are kept by email, not by user, so asking for one doesn't create an account: the
	account is made when the code is verified (see `backends.py`). Only the newest code for
	an address works, for MAX_ATTEMPTS tries. The rows also drive the send limits
	(SEND_COOLDOWN between codes, SENDS_PER_HOUR per address).
	"""

	email = models.EmailField(db_index=True)
	code = models.CharField(max_length=10)
	created_at = models.DateTimeField(auto_now_add=True)
	is_used = models.BooleanField(default=False)
	ttl_seconds = models.IntegerField(default=300)  # 5 minutes by default
	attempts = models.PositiveSmallIntegerField(default=0)  # tries used; the code dies at MAX_ATTEMPTS

	MAX_ATTEMPTS = 5
	SEND_COOLDOWN = 60      # seconds between codes to one address
	SENDS_PER_HOUR = 5      # codes to one address per hour

	class Meta:
		indexes = [models.Index(fields=['email', 'created_at'])]

	def __str__(self):
		return f"OTP for {self.email} - {'used' if self.is_used else 'active'}"

	def is_expired(self):
		return timezone.now() > self.created_at + datetime.timedelta(seconds=self.ttl_seconds)

	@staticmethod
	def normalise(email):
		return (email or '').strip().lower()

	@classmethod
	def generate_for_email(cls, email, length=6, ttl_seconds=300):
		"""Create and return a new code for this address (cryptographically random digits)."""
		email = cls.normalise(email)
		# Only the newest code works: sending a new one cancels the old ones, so asking for
		# more codes doesn't give a guesser more chances. Rows older than a day are no use
		# to the send limits either, so they go.
		cls.objects.filter(email=email, is_used=False).update(is_used=True)
		cls.objects.filter(email=email, created_at__lt=timezone.now() - datetime.timedelta(days=1)).delete()
		code = ''.join(secrets.choice('0123456789') for _ in range(length))
		return cls.objects.create(email=email, code=code, ttl_seconds=ttl_seconds)

	@classmethod
	def generate_for_user(cls, user, **kwargs):
		return cls.generate_for_email(user.email, **kwargs)

	@classmethod
	def current_for(cls, email):
		"""The newest code for this address, if it hasn't been used, cancelled or run out of tries."""
		otp = cls.objects.filter(email=cls.normalise(email), is_used=False).order_by('-created_at').first()
		if otp is None or otp.is_expired() or otp.attempts >= cls.MAX_ATTEMPTS:
			return None
		return otp

	@classmethod
	def send_wait(cls, email):
		"""Seconds until another code may go to this address (0 = now)."""
		email = cls.normalise(email)
		now = timezone.now()
		recent = list(cls.objects.filter(email=email, created_at__gte=now - datetime.timedelta(hours=1))
		              .order_by('-created_at').values_list('created_at', flat=True)[:cls.SENDS_PER_HOUR])
		if not recent:
			return 0
		waits = [cls.SEND_COOLDOWN - (now - recent[0]).total_seconds()]
		if len(recent) >= cls.SENDS_PER_HOUR:
			waits.append(3600 - (now - recent[-1]).total_seconds())
		return max(0, int(max(waits) + 0.999))



class Announcement(models.Model):
    """Product news written in Django admin and sent to users who opted into "Tips & updates"."""

    title      = models.CharField(max_length=200)
    body       = models.TextField()
    link       = models.CharField(max_length=500, blank=True, help_text="Optional path or URL, e.g. /cookbook/")
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at    = models.DateTimeField(null=True, blank=True)
    recipients = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title
