"""A versao do componente vem do VERSION ao lado do modulo."""
import runpy
import shutil
import tempfile
import unittest
from pathlib import Path

from liceu_protocol import liceu_conformance, version


class VersaoKit(unittest.TestCase):
    def test_versao_do_pacote(self):
        self.assertEqual(liceu_conformance.KIT_VERSION, version()["conformance_kit"])

    def test_modulo_avulso_acompanha_mudanca_de_versao(self):
        with tempfile.TemporaryDirectory() as pasta:
            modulo = shutil.copy(liceu_conformance.__file__, pasta)
            fonte = Path(pasta) / "VERSION"
            fonte.write_text("constitution=1.0.0\nconformance_kit=9.8.7\n", encoding="utf-8")
            self.assertEqual(runpy.run_path(modulo)["KIT_VERSION"], "9.8.7")
