# RETIRED (QP-G88). This script wrote question content -- statement, starters,
# wrappers or hidden tests -- through `django.setup()` with the default
# settings, whose default database alias is PRODUCTION in this repository, with
# no pre-image, role gate, review or audit record (GR-98, GR-108). It now exits
# before importing Django or touching any database. The code below is kept only
# as the record of what it did; change existing questions through the reviewed
# remediation commands instead.
raise SystemExit(
    "update_db_missing_ranges.py is retired (QP-G88): it wrote question content against the "
    "default database alias with no pre-image, review or audit record. "
    "Nothing was read or written.")

from groups.models import Question
import json

q = Question.objects.filter(title__icontains='Missing Ranges').first()
if q:
    q.content = """You are given an inclusive range [lower, upper] and a sorted unique integer array nums, where all elements are within the inclusive range.

A number x is considered missing if x is in the range [lower, upper] and x is not in nums.

Return the shortest sorted list of ranges that exactly covers all the missing numbers. That is, no element of nums is included in any of the ranges, and each missing number is covered by one of the ranges.

Example 1:
Input: nums = [0,1,3,50,75], lower = 0, upper = 99
Output: [[2,2],[4,49],[51,74],[76,99]]
Explanation: The ranges are:
[2,2]
[4,49]
[51,74]
[76,99]

Example 2:
Input: nums = [-1], lower = -1, upper = -1
Output: []
Explanation: There are no missing ranges since there are no missing numbers.

Constraints:
-10^9 <= lower <= upper <= 10^9
0 <= nums.length <= 100
lower <= nums[i] <= upper
All the values of nums are unique.
"""
    q.boilerplate_code = {
        "python": "class Solution:\n    def findMissingRanges(self, nums: list[int], lower: int, upper: int) -> list[list[int]]:\n        pass"
    }
    q.save()
    print('Updated question:', q.title)
else:
    print('Question not found.')
