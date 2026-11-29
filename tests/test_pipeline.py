from pathlib import Path
from src.pipeline import run_pipeline

def test_demo_pipeline_end_to_end(tmp_path: Path):
    (tmp_path / "data").mkdir(parents=True)
    src_univ = Path(__file__).resolve().parent.parent / "data" / "universe.csv"
    (tmp_path / "data" / "universe.csv").write_text(src_univ.read_text(encoding="utf-8"), encoding="utf-8")
    payload = run_pipeline(repo_root=tmp_path, demo=True, limit=3)
    assert len(payload["companies"]) == 3
    assert (tmp_path / "data" / "latest.json").exists()
