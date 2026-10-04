from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.db.models import F

# Register your models here.
from .models import (
    StudyGroup, StudyMaterial, Topic, Question,
    CodingPortal, CodeSubmission, UserCodingProfile
)

User = get_user_model()


@admin.register(User)
class SparkLMUserAdmin(UserAdmin):
    """
    Django's stock UserAdmin plus one action.

    Registered here because `groups.User` is the AUTH_USER_MODEL and was not
    previously in the admin at all — so the only way to revoke a compromised
    account's sessions was a shell. Subclassing UserAdmin rather than
    ModelAdmin keeps the password-hash widget, the permissions layout, and
    the add/change form split that Django provides; a bare ModelAdmin would
    expose the raw password field as an editable text input.
    """

    actions = ["revoke_all_sessions"]

    @admin.action(description="Revoke all sessions (invalidate every JWT)")
    def revoke_all_sessions(self, request, queryset):
        """
        The counterpart to /api/auth/logout-all/ for when the account holder
        cannot act — compromise, offboarding, abuse. Atomic increment for the
        same reason as the endpoint: two concurrent revocations must not
        collapse into one.
        """
        updated = queryset.update(token_version=F("token_version") + 1)
        self.message_user(
            request,
            f"Revoked all sessions for {updated} user(s). Their next request "
            f"with an existing token will return 401.",
        )

# Register your models so they show up in the Admin Dashboard!
admin.site.register(StudyGroup)
admin.site.register(StudyMaterial)
admin.site.register(Topic)
admin.site.register(CodingPortal)
admin.site.register(UserCodingProfile)


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    search_fields = ['title']
    list_display = ['title', 'topic', 'base_difficulty', 'status', 'trust_state']
    list_filter = ['topic', 'status', 'trust_state']

    # Read-only (M2 P2.7c, extended P2.7g-3).
    #
    # `status` and `trust_state` are the outputs of a pipeline — static
    # reconciliation, an approved reference solution, oracle agreement, the
    # mutation gate and human approval. A form field would let any staff
    # account assert all of that with a dropdown, which is the single easiest
    # way to reintroduce untrusted grading truth.
    #
    # P2.7g-3 adds the GRADING ARTIFACT itself. Locking the two flags while
    # leaving the artifact editable protected the label and not the thing it
    # labels: a staff account could approve a question, then edit its hidden
    # tests through this form, and the approval would still read as valid to
    # anyone looking at the row. The digest catches that at promotion — but
    # only at promotion, and only if someone tries. Making the inputs readonly
    # means the artifact can change through exactly one path: the review and
    # approval workflow, which records who, what and when.
    #
    # This is a narrowing, and it is deliberate. Editing a question's content
    # now requires a code path that leaves evidence.
    #
    # D-core Phase 0 finishes the narrowing: the admin is now VIEW-ONLY for
    # questions. The previous list left `topic`, `title`, `base_difficulty`
    # and `verified_language` editable — the last one being the language a
    # verified question counts as trusted in, editable by dropdown — and
    # left Add and Delete enabled, so a staff account could create a question
    # outside every pipeline or delete one together with the learner history
    # that cascaded from it. Every field is read-only and both actions are
    # gone; questions change only through the gated commands, and are retired
    # rather than deleted.
    readonly_fields = [
        'topic', 'title', 'base_difficulty',
        'status', 'trust_state', 'verified_language',
        'content', 'hidden_test_cases', 'boilerplate_code',
        'hidden_wrapper_code', 'execution_contract_version',
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CodeSubmission)
class CodeSubmissionAdmin(admin.ModelAdmin):
    search_fields = ['question__title', 'user__username']
    list_display = ['user', 'question', 'status', 'language', 'submitted_at']
    list_filter = ['status', 'language']

    # Learner history (D-core Phase 0). A submission is the record of what a
    # learner did and what they were told; it is evidence for every learner
    # model that reads it, so it is viewable here and never editable or
    # deletable.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False