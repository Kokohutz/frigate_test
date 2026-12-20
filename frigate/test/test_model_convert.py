"""Unit tests for frigate.util.model_convert."""

import asyncio
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frigate.util import model_convert as mc


class _FakeUpload:
    def __init__(self, data: bytes):
        self._buf = io.BytesIO(data)

    async def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)


class TestModelConvert(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.mkdtemp()
        p = patch.object(mc, "MODEL_CACHE_DIR", self.cache)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.cache, True)
        mc.JOBS.clear()

    def _job(self, name="model.onnx", target=mc.TargetFormat.onnx, fmt=None):
        return mc.ConversionJob(
            job_id=f"job{len(mc.JOBS)}",
            source_filename=name,
            source_format=fmt or mc.SourceFormat.onnx,
            target_format=target,
        )

    def test_upload_name_cannot_inject_into_conversion_script(self):
        """Paths go through argv; the script text never contains them."""
        evil = 'x";__import__("os").system("touch /tmp/pwned");".pt'
        staged = asyncio.run(
            mc.stage_upload_stream(_FakeUpload(b"PK\x03\x04data"), evil, 1 << 20)
        )
        self.addCleanup(mc.cleanup_stage, staged)
        job = self._job(name=evil, fmt=mc.SourceFormat.pytorch)

        with patch.object(mc, "_run_subprocess", return_value=False) as run:
            mc.run_conversion(job, staged)

        cmd = run.call_args[0][1]
        script = cmd[2]
        self.assertNotIn(str(staged), script)
        self.assertNotIn("pwned", script)
        self.assertIn(str(staged), cmd[3:])
        self.assertEqual(job.status, "error")

    def test_stream_upload_enforces_limit_and_cleans_up(self):
        with self.assertRaises(mc.UploadTooLarge):
            asyncio.run(mc.stage_upload_stream(_FakeUpload(b"a" * 100), "m.onnx", 10))
        leftovers = list(Path(tempfile.gettempdir()).glob("argus_model_*/m.onnx"))
        self.assertEqual(leftovers, [])

    def test_stream_upload_strips_directories(self):
        staged = asyncio.run(
            mc.stage_upload_stream(_FakeUpload(b"abc"), "../../etc/m.onnx", 10)
        )
        self.addCleanup(mc.cleanup_stage, staged)
        self.assertEqual(staged.name, "m.onnx")
        self.assertTrue(staged.parent.name.startswith("argus_model_"))

    def test_same_stem_jobs_do_not_collide(self):
        outputs = []
        for content in (b"first", b"second"):
            staged = asyncio.run(
                mc.stage_upload_stream(_FakeUpload(content), "model.onnx", 100)
            )
            job = self._job()
            mc.register_job(job)
            mc.run_conversion(job, staged)
            mc.cleanup_stage(staged)
            self.assertEqual(job.status, "done", job.message)
            outputs.append(Path(job.output_path))
        self.assertNotEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0].read_bytes(), b"first")
        self.assertEqual(outputs[1].read_bytes(), b"second")

    def test_finished_jobs_are_pruned(self):
        for i in range(mc.MAX_FINISHED_JOBS + 5):
            job = self._job()
            job.job_id = f"j{i}"
            job.status = "done"
            mc.register_job(job)
        self.assertLessEqual(len(mc.JOBS), mc.MAX_FINISHED_JOBS)
        self.assertIn(f"j{mc.MAX_FINISHED_JOBS + 4}", mc.JOBS)


if __name__ == "__main__":
    unittest.main()
