import os, subprocess, sys, tempfile

def test_alembic_upgrade_downgrade():
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    db = os.path.join(tempfile.mkdtemp(), "alembic_test.db")
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db}"}
    for args in (["upgrade", "head"], ["downgrade", "base"], ["upgrade", "head"]):
        r = subprocess.run([sys.executable, "-m", "alembic", *args],
                           cwd=backend, env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
