from dj_rest_auth.serializers import PasswordResetConfirmSerializer, TokenSerializer
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from rest_framework import serializers
from rest_framework.authtoken.models import Token
from rest_framework.relations import PrimaryKeyRelatedField

from tasks import recurrence
from tasks.models import Project, Tag, TaskComment, TaskItem, TaskTemplate

__author__ = "andrei"


class TaskCommentSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskComment
        fields = ("id", "task", "description", "user", "user_username", "timestamp")

    # Author is set server-side from the request user (see TaskCommentViewSet.perform_create);
    # clients POST only `task` + `description`. `user_username` is a read-only display convenience.
    user = PrimaryKeyRelatedField(read_only=True)
    user_username = serializers.CharField(source="user.username", read_only=True)


class TagBaseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ("id", "name", "color", "slug")

    id = serializers.IntegerField(read_only=False, required=False)


class TagSerializer(TagBaseSerializer):
    class Meta:
        model = Tag
        fields = ("id", "slug", "name", "description", "color", "count")

    count = serializers.SerializerMethodField()

    def get_count(self, obj):
        return obj.tasks.count()


def notion_page_url(task):
    """URL of the task's mirrored Notion page, or None when it is not synced.

    Lives here rather than on the model so the ``tasks`` app keeps no hard dependency on the
    integration: if the link table is absent the attribute simply is not there.
    """
    link = getattr(task, "notion_link", None)
    return link.url if link is not None else None


def volunhub_source(task):
    """The task's VolunHub link as the UI needs it, or None when it never came from VolunHub.

    Soft lookup for the same reason as :func:`notion_page_url`. ``state`` is ``active`` while synced
    and ``removed`` once the task left the user's VolunHub list (``removed_reason`` says why).
    """
    link = getattr(task, "volunhub_link", None)
    if link is None:
        return None
    return {
        "url": link.url,
        "state": link.state,
        "removed_reason": link.removed_reason or None,
        "error": link.last_error or None,
    }


class TaskSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskItem
        fields = (
            "id",
            "title",
            "description",
            "start_date",
            "end_date",
            "estimated_time",
            "parent_task",
            "parent_task_title",
            "status",
            "owner",
            "priority",
            "completed",
            "tags",
            "completed_date",
            "created_date",
            "changed_date",
            "order",
            "project",
            "comments",
            "for_today",
            "template",
            "template_title",
            "notion_url",
            "volunhub",
        )

    tags = PrimaryKeyRelatedField(queryset=Tag.objects.all(), many=True, allow_null=True, required=False)
    # Owner is set server-side from the request user (see TaskItemViewSet.perform_create); clients
    # cannot assign or reassign it.
    owner = PrimaryKeyRelatedField(read_only=True)
    comments = TaskCommentSerializer(many=True, read_only=True)
    # Read-only context for the detail view: the recurring template that spawned this task and the
    # parent task, surfaced as titles so the UI can render a badge/link without a second fetch.
    template = PrimaryKeyRelatedField(read_only=True)
    template_title = serializers.CharField(source="template.title", read_only=True, default=None)
    parent_task_title = serializers.CharField(source="parent_task.title", read_only=True, default=None)
    # Lets the UI badge a task that is mirrored to Notion and link straight to its page.
    notion_url = serializers.SerializerMethodField()
    # Badges a task imported from VolunHub (or one removed from it) and links to it there.
    volunhub = serializers.SerializerMethodField()

    def get_notion_url(self, task):
        return notion_page_url(task)

    def get_volunhub(self, task):
        return volunhub_source(task)


class TaskListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for the (windowed) task list — omits nested comments.

    Comments are only rendered on the detail view, which uses ``TaskSerializer``.
    """

    class Meta:
        model = TaskItem
        fields = (
            "id",
            "title",
            "description",
            "start_date",
            "end_date",
            "estimated_time",
            "parent_task",
            "status",
            "owner",
            "priority",
            "completed",
            "tags",
            "completed_date",
            "changed_date",
            "order",
            "project",
            "for_today",
            "template",
            "template_title",
            "notion_url",
            "volunhub",
        )

    tags = PrimaryKeyRelatedField(queryset=Tag.objects.all(), many=True, allow_null=True, required=False)
    owner = PrimaryKeyRelatedField(read_only=True)
    # Lets the list mark tasks generated from a recurring template (see add-recurring-tasks).
    template = PrimaryKeyRelatedField(read_only=True)
    template_title = serializers.CharField(source="template.title", read_only=True, default=None)
    notion_url = serializers.SerializerMethodField()
    volunhub = serializers.SerializerMethodField()

    def get_notion_url(self, task):
        return notion_page_url(task)

    def get_volunhub(self, task):
        return volunhub_source(task)


class ProjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = Project
        fields = ("id", "slug", "title", "description", "start_date", "end_date", "tags")

    # tasks = TaskSerializer(many=True, read_only=True)
    # slug = serializers.ReadOnlyField()
    # `allow_null` mirrors the model (both dates are nullable) — without it the UI cannot save a
    # project that simply has no dates, which is the common case.
    start_date = serializers.DateTimeField(required=False, allow_null=True, format="%d/%m/%Y")
    end_date = serializers.DateTimeField(required=False, allow_null=True, format="%d/%m/%Y")


class TaskTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskTemplate
        fields = (
            "id",
            "title",
            "description",
            "priority",
            "estimated_time",
            "project",
            "tags",
            "frequency",
            "interval",
            "day_of_month",
            "weekdays",
            "month_of_year",
            "start_on",
            "end_on",
            "rrule",
            "lead_time_days",
            "skip_if_previous_open",
            "is_active",
            "last_generated_occurrence",
            "schedule_summary",
            "next_occurrence",
            "created_date",
            "changed_date",
        )
        read_only_fields = ("last_generated_occurrence", "created_date", "changed_date")

    tags = PrimaryKeyRelatedField(queryset=Tag.objects.all(), many=True, allow_null=True, required=False)
    # Owner is set server-side (see TaskTemplateViewSet.perform_create); clients cannot assign it.
    schedule_summary = serializers.SerializerMethodField()
    next_occurrence = serializers.SerializerMethodField()

    def get_schedule_summary(self, obj):
        return recurrence.schedule_summary(obj)

    def get_next_occurrence(self, obj):
        nxt = recurrence.next_occurrence(obj)
        return nxt.isoformat() if nxt else None

    def validate_interval(self, value):
        if value < 1:
            raise serializers.ValidationError("Interval must be at least 1.")
        return value

    def validate_day_of_month(self, value):
        if value is not None and not (1 <= value <= 31):
            raise serializers.ValidationError("day_of_month must be between 1 and 31.")
        return value

    def validate_month_of_year(self, value):
        if value is not None and not (1 <= value <= 12):
            raise serializers.ValidationError("month_of_year must be between 1 and 12.")
        return value

    def validate_weekdays(self, value):
        if value and any(not (0 <= wd <= 6) for wd in value):
            raise serializers.ValidationError("weekdays must be integers 0 (Monday)–6 (Sunday).")
        return value

    def validate(self, attrs):
        start_on = attrs.get("start_on", getattr(self.instance, "start_on", None))
        end_on = attrs.get("end_on", getattr(self.instance, "end_on", None))
        if start_on and end_on and end_on < start_on:
            raise serializers.ValidationError({"end_on": "end_on must be on or after start_on."})
        return attrs


class UserTokenSerializer(TokenSerializer):
    class Meta:
        model = Token
        fields = ("key", "user", "role")

    user = serializers.SerializerMethodField("user_username")
    role = serializers.SerializerMethodField("user_role")

    def user_username(self, obj):
        return obj.user.username

    def user_role(self, obj):
        #   TODO: implement roles
        return "admin"


INVALID_RESET_LINK = "Invalid or expired password reset link."


class PasswordResetConfirmUniformSerializer(PasswordResetConfirmSerializer):
    """Answers one identical error for a bad uid, an unknown user and a bad token.

    The stock serializer reports ``uid`` vs ``token`` separately, which tells an attacker whether a
    primary key exists. Password-validation errors are only reported once uid and token are valid.
    """

    def validate(self, attrs):
        user = None
        try:
            user = get_user_model()._default_manager.get(pk=force_str(urlsafe_base64_decode(attrs["uid"])))
        except (TypeError, ValueError, OverflowError, get_user_model().DoesNotExist):
            pass
        if user is None or not default_token_generator.check_token(user, attrs["token"]):
            raise serializers.ValidationError({"non_field_errors": [INVALID_RESET_LINK]})

        self.user = user
        self.set_password_form = SetPasswordForm(user=user, data=attrs)
        if not self.set_password_form.is_valid():
            raise serializers.ValidationError(self.set_password_form.errors)
        return attrs
