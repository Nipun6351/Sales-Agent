from app.database import init_db, get_stats

def test_database_initializes():
    init_db()
    stats = get_stats()
    assert "leads" in stats
    assert "conversation_messages" in stats
