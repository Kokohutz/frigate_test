from peewee import (
    BlobField,
    BooleanField,
    CharField,
    CompositeKey,
    DateTimeField,
    FloatField,
    ForeignKeyField,
    IntegerField,
    Model,
    TextField,
)
from playhouse.sqlite_ext import JSONField


class Event(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    label = CharField(index=True, max_length=20)
    sub_label = CharField(max_length=100, null=True)
    camera = CharField(index=True, max_length=20)
    start_time = DateTimeField()
    end_time = DateTimeField()
    top_score = (
        FloatField()
    )  # TODO remove when columns can be dropped without rebuilding table
    score = (
        FloatField()
    )  # TODO remove when columns can be dropped without rebuilding table
    false_positive = BooleanField()
    zones = JSONField()
    thumbnail = TextField()
    has_clip = BooleanField(default=True)
    has_snapshot = BooleanField(default=True)
    region = (
        JSONField()
    )  # TODO remove when columns can be dropped without rebuilding table
    box = (
        JSONField()
    )  # TODO remove when columns can be dropped without rebuilding table
    area = (
        IntegerField()
    )  # TODO remove when columns can be dropped without rebuilding table
    ratio = FloatField(
        default=1.0
    )  # TODO remove when columns can be dropped without rebuilding table
    plus_id = CharField(max_length=30)
    model_hash = CharField(max_length=32)
    detector_type = CharField(max_length=32)
    model_type = CharField(max_length=32)
    data = JSONField()  # ex: tracked object box, region, etc.


class Timeline(Model):
    timestamp = DateTimeField()
    camera = CharField(index=True, max_length=20)
    source = CharField(index=True, max_length=20)  # ex: tracked object, audio, external
    source_id = CharField(index=True, max_length=30)
    class_type = CharField(max_length=50)  # ex: entered_zone, audio_heard
    data = JSONField()  # ex: tracked object id, region, box, etc.


# Somebody's name stays when all tracked objects that had it are gone
class KnownName(Model):
    id = IntegerField(primary_key=True)
    kind = CharField(max_length=20)  # people, vehicles, animals, or another label
    name = CharField(max_length=100)
    created_at = DateTimeField()
    picture = BlobField(null=True)  # WebP
    picture_of = CharField(null=True, max_length=30)  # the object that it shows
    camera = CharField(null=True, max_length=20)  # where that was seen

    class Meta:
        indexes = ((("kind", "name"), True),)


class Appearance(Model):
    """What somebody looked like, in numbers that only tell who is alike."""

    event = CharField(null=False, primary_key=True, max_length=30)
    time = DateTimeField()  # when they came
    models = CharField(null=True, max_length=40)  # what has made the numbers
    stage = IntegerField(default=0)  # what was looked at, see Stage in people/store.py
    tries = IntegerField(default=0)  # how often that has failed
    faces = BlobField(null=True)  # 128 numbers with 16 bits for each face
    quality = JSONField(
        null=True
    )  # how well the model could make out each face, 0 to 1
    detail = JSONField(null=True)  # how much of each face can be seen
    places = JSONField(null=True)  # where each face was, see Looks in people/store.py
    clothes = BlobField(null=True)  # 256 numbers with 16 bits
    person = IntegerField(null=True)  # id of their KnownName
    by_hand = BooleanField(default=False)  # whether somebody has said who it is
    ruled_out = JSONField(null=True)  # ids of those that somebody has said it isn't
    ignored = BooleanField(default=False)  # whether nobody wants to know who it is


class PlateReading(Model):
    """What the license plate of a vehicle says."""

    event = CharField(null=False, primary_key=True, max_length=30)
    time = DateTimeField()  # when it came
    models = CharField(null=True, max_length=40)  # what has read it
    stage = IntegerField(default=0)  # what was looked at, see Stage in plates/store.py
    tries = IntegerField(default=0)  # how often that has failed
    text = CharField(null=True, max_length=20)  # NULL = nobody could read anything
    certainty = FloatField(null=True)  # 0 to 1
    # the rest of a Reading, see plates/reading.py
    evidence = BlobField(null=True)
    votes = FloatField(null=True)
    width = FloatField(null=True)
    picture = BlobField(null=True)  # WebP or JPEG
    by_hand = BooleanField(default=False)  # whether somebody has entered the text
    ruled_out = IntegerField(null=True)  # id of the KnownName that it isn't


class KnownPlate(Model):
    """Whose license plate it is."""

    # the same for plates that can't be told apart, see plates/reading.py
    pooled = CharField(null=False, primary_key=True, max_length=20)
    text = CharField(max_length=20)
    vehicle = IntegerField(index=True)  # id of its KnownName
    created_at = DateTimeField()


class PictureMeaning(Model):
    """What the saved picture of a tracked object shows, as numbers."""

    event = CharField(null=False, primary_key=True, max_length=30)
    kind = CharField(max_length=40)  # which model has looked at it
    # see frigate/pictures/meaning.py, NULL = nobody could open the picture
    numbers = BlobField(null=True)


class KnownWords(Model):
    """What somebody has searched for, as numbers that pictures can be compared with."""

    text = CharField(null=False, primary_key=True, max_length=200)
    kind = CharField(max_length=40)  # of the model
    numbers = BlobField()
    by_admin = BooleanField(default=False)  # whether messages may rely on it
    used_at = DateTimeField()


class Regions(Model):
    camera = CharField(null=False, primary_key=True, max_length=20)
    grid = JSONField()  # json blob of grid
    last_update = DateTimeField()


class Recordings(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    path = CharField(unique=True)
    start_time = DateTimeField()
    end_time = DateTimeField()
    duration = FloatField()
    motion = IntegerField(null=True)
    objects = IntegerField(null=True)
    dBFS = IntegerField(null=True)
    segment_size = FloatField(default=0)  # this should be stored as MB
    regions = IntegerField(null=True)
    motion_heatmap = JSONField(null=True)  # 16x16 grid, 256 values (0-255)
    keyframes = JSONField(null=True)  # ms offsets; NULL = unprobed (legacy rows)
    stream_type = CharField(default="main", max_length=8)
    has_audio = BooleanField(null=True)  # NULL = unknown (legacy rows)
    audio_rate = IntegerField(null=True)  # Hz; NULL = unknown (legacy rows)
    audio_codec = CharField(null=True, max_length=20)  # NULL = unknown (legacy rows)
    video_codec = CharField(null=True, max_length=20)  # NULL = unknown (legacy rows)
    audio_duration = FloatField(null=True)  # seconds of audio samples; NULL = unknown
    second_look = IntegerField(null=True)  # how good the model was; NULL = not yet
    moved_from = CharField(null=True, max_length=20)  # the camera before this one
    # how remarkable the sound is that nobody has named yet; 0 = nothing left to do,
    # NULL = not recorded to be listened to
    sound = FloatField(null=True)


class ExportCase(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    name = CharField(index=True, max_length=100)
    description = TextField(null=True)
    created_at = DateTimeField()
    updated_at = DateTimeField()


class Export(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    name = CharField(index=True, max_length=100)
    date = DateTimeField()
    video_path = CharField(unique=True)
    thumb_path = CharField(unique=True)
    in_progress = BooleanField()
    export_case = ForeignKeyField(
        ExportCase,
        null=True,
        backref="exports",
        column_name="export_case_id",
    )
    # peewee adds this accessor for the export_case column at runtime
    export_case_id: str | None


class ReviewSegment(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    start_time = DateTimeField()
    end_time = DateTimeField()
    severity = CharField(max_length=30)  # alert, detection
    thumb_path = CharField(unique=True)
    data = JSONField()  # additional data about detection like list of labels, zone, areas of significant motion


class UserReviewStatus(Model):
    user_id = CharField(max_length=30)
    review_segment = ForeignKeyField(ReviewSegment, backref="user_reviews")
    has_been_reviewed = BooleanField(default=False)

    class Meta:
        indexes = ((("user_id", "review_segment"), True),)


class Previews(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    path = CharField(unique=True)
    start_time = DateTimeField()
    end_time = DateTimeField()
    duration = FloatField()


# Used for temporary table in record/cleanup.py
class RecordingsToDelete(Model):
    id = CharField(null=False, primary_key=False, max_length=30)

    class Meta:
        temporary = True


class User(Model):
    username = CharField(null=False, primary_key=True, max_length=30)
    role = CharField(
        max_length=20,
        default="admin",
    )
    password_hash = CharField(null=False, max_length=120)
    password_changed_at = DateTimeField(null=True)
    notification_tokens = JSONField()
    totp_secret = CharField(null=True, max_length=64)
    totp_enabled = BooleanField(default=False)
    recovery_codes = TextField(null=True)

    @classmethod
    def get_allowed_cameras(
        cls, role: str, roles_dict: dict[str, list[str]], all_camera_names: set[str]
    ) -> list[str]:
        if role not in roles_dict:
            return []  # Invalid role grants no access
        allowed = roles_dict[role]
        if not allowed:  # Empty list means all cameras
            return list(all_camera_names)

        return [cam for cam in allowed if cam in all_camera_names]


class Trigger(Model):
    camera = CharField(max_length=20)
    name = CharField()
    type = CharField(max_length=10)
    data = TextField()
    threshold = FloatField()
    model = CharField(max_length=30)
    embedding = BlobField()
    triggering_event_id = CharField(max_length=30)
    last_triggered = DateTimeField()

    class Meta:
        primary_key = CompositeKey("camera", "name")


class AuditLog(Model):
    id = IntegerField(primary_key=True)
    timestamp = FloatField()
    user = CharField(null=False, max_length=100)
    action = CharField(null=False, max_length=50)
    ip = CharField(null=True, max_length=45)
    details = TextField(null=True)

    class Meta:
        table_name = "audit_log"


class WebAuthnCredential(Model):
    id = IntegerField(primary_key=True)
    username = CharField(null=False, max_length=100)
    credential_id = CharField(null=False, unique=True)
    public_key = TextField(null=False)
    sign_count = IntegerField(default=0)
    name = CharField(null=False, max_length=200, default="")
    created_at = FloatField()
    last_used = FloatField(null=True)

    class Meta:
        table_name = "webauthn_credentials"


class Notice(Model):
    id = CharField(null=False, primary_key=True, max_length=150)
    kind = CharField(index=True, max_length=50)
    scope = CharField(max_length=100, null=True)
    params = JSONField()
    first_seen = DateTimeField()
    last_seen = DateTimeField()
    count = IntegerField(default=1)
    # hidden until the next occurrence
    acknowledged_at = DateTimeField(null=True)
    # hidden for good
    muted_at = DateTimeField(null=True)


class NoticeStats(Model):
    kind = CharField(null=False, primary_key=True, max_length=50)
    occurrences = IntegerField(default=0)
    acknowledgements = IntegerField(default=0)
    mutes = IntegerField(default=0)
    first_seen = DateTimeField()
    last_seen = DateTimeField()
    # lifetime counts when the current analytics install ID was created
    reported_occurrences = IntegerField(default=0)
    reported_acknowledgements = IntegerField(default=0)
    reported_mutes = IntegerField(default=0)
