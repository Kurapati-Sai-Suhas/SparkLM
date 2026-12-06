# RETIRED (QP-G88). This script wrote question content -- statement, starters,
# wrappers or hidden tests -- through `django.setup()` with the default
# settings, whose default database alias is PRODUCTION in this repository, with
# no pre-image, role gate, review or audit record (GR-98, GR-108). It now exits
# before importing Django or touching any database. The code below is kept only
# as the record of what it did; change existing questions through the reviewed
# remediation commands instead.
raise SystemExit(
    "update_db.py is retired (QP-G88): it wrote question content against the "
    "default database alias with no pre-image, review or audit record. "
    "Nothing was read or written.")

from groups.models import Question

q = Question.objects.get(id=119)
if q:
    q.content = """Given an integer `rowIndex`, return the **`rowIndex`-th (0-indexed)** row of the Pascal's triangle.

In Pascal's triangle, each number is the sum of the two numbers directly above it.

**Example 1:**
```
Input: rowIndex = 3
Output: [1,3,3,1]
```

**Example 2:**
```
Input: rowIndex = 0
Output: [1]
```

**Example 3:**
```
Input: rowIndex = 1
Output: [1,1]
```

**Constraints:**
* `0 <= rowIndex <= 33`"""
    q.starter_code = """class Solution:
    def getRow(self, rowIndex: int) -> list[int]:
        # TODO: Implement your solution for Pascal's Triangle II
        pass"""
    q.save()
    print('Updated question:', q.title)
else:
    print('Question not found.')
