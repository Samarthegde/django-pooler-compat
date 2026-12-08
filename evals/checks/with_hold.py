"""iterator() in autocommit (case pgdog-iterator-with-hold).

"default" reads the first chunk, "other" runs a short write transaction, then
"default" reads the rest.
"""

from django.db import transaction

from case_app import CHUNK, ROWS, Item, check_healthy, other_copy_writes


def test_iterator_reads_all_rows():
    rows = Item.objects.using("default").iterator(chunk_size=CHUNK)
    count = 0
    for _ in rows:
        count += 1
        if count == CHUNK:
            break
    with transaction.atomic(using="other"):
        other_copy_writes()
        for _ in rows:
            count += 1
    assert count == ROWS
    check_healthy()
