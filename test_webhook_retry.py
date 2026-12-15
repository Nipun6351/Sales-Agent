
from concurrent.futures import ThreadPoolExecutor, as_completed

from app.database import (
    init_db,
    claim_message_processing,
    get_connection,
)

init_db()

number_of_threads = 20
writes_per_thread = 5
total_writes = number_of_threads * writes_per_thread

test_prefix = "wamid.sqlite-concurrency-test-"

def perform_write(index):
    message_id = f"{test_prefix}{index:03d}"

    return claim_message_processing(
        message_id,
        "919999999999"
    )


try:
    print("Starting concurrent SQLite write test...")
    print("Threads:", number_of_threads)
    print("Total writes:", total_writes)

    successful_writes = 0
    errors = []

    with ThreadPoolExecutor(max_workers=number_of_threads) as executor:
        futures = [
            executor.submit(perform_write, i)
            for i in range(total_writes)
        ]

        for future in as_completed(futures):
            try:
                if future.result():
                    successful_writes += 1
            except Exception as exc:
                errors.append(str(exc))

    conn = get_connection()

    row = conn.execute(
        """
        SELECT COUNT(*) AS total
        FROM processed_messages
        WHERE message_id LIKE ?
        """,
        (test_prefix + "%",)
    ).fetchone()

    database_records = row["total"]
    conn.close()

    print("\nSuccessful writes:", successful_writes)
    print("Database records:", database_records)
    print("Errors:", len(errors))

    if errors:
        print("First error:", errors[0])

    assert successful_writes == total_writes
    assert database_records == total_writes
    assert len(errors) == 0

    print("\nPASS: Concurrent SQLite writes completed successfully.")

finally:
    conn = get_connection()
    conn.execute(
        "DELETE FROM processed_messages WHERE message_id LIKE ?",
        (test_prefix + "%",)
    )
    conn.commit()
    conn.close()

    print("Test records cleaned up.")
