import os
import sys
import django

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LearnLM.settings')
# QP-G88: four raw DELETEs of learner history (submissions, mastery, coach
# logs, recommendations) against the DEFAULT alias -- production in this
# repository. Gated exactly like `seed_data`: a disposable SPARKLM_ENV AND an
# explicit flag, checked before Django is even set up.
from common.environment import require_disposable_environment  # noqa: E402

require_disposable_environment(
    "scripts/clear_rows.py (deletes all learner submission history)",
    acknowledged="--wipe-learner-history" in sys.argv)

django.setup()

from django.db import connection

with connection.cursor() as cursor:
    cursor.execute('DELETE FROM groups_usertopicmastery;')
    cursor.execute('DELETE FROM groups_codesubmission;')
    cursor.execute('DELETE FROM groups_agenticcoachlog;')
    cursor.execute('DELETE FROM groups_recommendationlog;')

print("Cleared conflicting rows successfully!")
