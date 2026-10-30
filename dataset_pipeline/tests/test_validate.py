import json
import tempfile
import unittest
from pathlib import Path

from src.validate_dataset import validate


class TestValidateDataset(unittest.TestCase):
    def _write_dataset(self, records, tmp_dir):
        json_path = Path(tmp_dir) / "forke_dataset.json"
        jsonl_path = Path(tmp_dir) / "forke_dataset.jsonl"

        with json_path.open("w", encoding="utf-8") as f:
            json.dump(records, f)

        with jsonl_path.open("w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        return str(json_path)

    def _make_valid_record(self, chunk_id="c-0001", text="Valid content here."):
        return {
            "chunk_id": chunk_id,
            "doc_id": "doc-0001",
            "title": "Test",
            "heading": "Heading",
            "source_url": "https://example.com",
            "chunk_index": 1,
            "char_count": len(text),
            "content_hash": "abc123",
            "text": text
        }

    def test_valid_dataset_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_dataset([self._make_valid_record()], tmp)
            self.assertTrue(validate(path))

    def test_missing_field_fails(self):
        record = self._make_valid_record()
        del record["heading"]
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_dataset([record], tmp)
            self.assertFalse(validate(path))

    def test_empty_text_fails(self):
        record = self._make_valid_record(text="")
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_dataset([record], tmp)
            self.assertFalse(validate(path))

    def test_duplicate_chunk_ids_fail(self):
        r1 = self._make_valid_record(chunk_id="dup")
        r2 = self._make_valid_record(chunk_id="dup")
        r2["content_hash"] = "different"
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_dataset([r1, r2], tmp)
            self.assertFalse(validate(path))

    def test_missing_file_fails(self):
        self.assertFalse(validate("nonexistent_file.json"))


if __name__ == "__main__":
    unittest.main()
