"""Regressoes S9 para a escala causal e os formatos do envelope E1."""
import unittest
from pathlib import Path

import yaml

from liceu_protocol import liceu_conformance as kit


class EscalaCausal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        registro = Path(kit.__file__).with_name("liceu_contract_registry.yaml")
        cls.cr = yaml.safe_load(registro.read_text(encoding="utf-8"))

    def test_degraus_comecam_em_um(self):
        for ordem, escala in enumerate(self.cr["escala_canonica"]["degraus"], start=1):
            with self.subTest(escala=escala):
                self.assertEqual(kit.ordem_da_escala(self.cr, escala), ordem)

    def test_nenhum_so_e_zero_para_tetos(self):
        self.assertIsNone(kit.ordem_da_escala(self.cr, "NENHUM"))
        self.assertEqual(kit.ordem_da_escala(self.cr, "NENHUM", tetos=True), 0)

    def test_descida_exige_escala_nos_dois_elos(self):
        for elo in ("causa", "efeito"):
            with self.subTest(elo=elo):
                causa = {"event_id": "causa", "scale": "LOCAL"}
                efeito = {"event_id": "efeito", "causation_id": "causa", "scale": "LOCAL"}
                kit.validar_descida([causa, efeito], self.cr)
                alvo = causa if elo == "causa" else efeito
                del alvo["scale"]
                with self.assertRaises(kit.Rejeicao) as erro:
                    kit.validar_descida([causa, efeito], self.cr)
                self.assertEqual(erro.exception.camada, "G6-CAUSAL")


class FormatosE1(unittest.TestCase):
    def test_hexadecimal_exige_64_caracteres_e_aceita_maiusculas(self):
        for campo in ("payload_hash", "envelope_fingerprint"):
            with self.subTest(campo=campo):
                validar, _ = kit.FORMATO_E1[campo]
                self.assertTrue(validar("ABCDEF01" * 8))
                self.assertFalse(validar("a" * 65))
                self.assertFalse(validar("a" * 63))

    def test_data_aceita_fuso_negativo_e_exige_separadores(self):
        for campo in ("observed_at", "emitted_at"):
            with self.subTest(campo=campo):
                validar, _ = kit.FORMATO_E1[campo]
                self.assertTrue(validar("2026-01-01T00:00:00-03:00"))
                self.assertTrue(validar("2026-01-01T00:00:00Z"))
                self.assertFalse(validar("2026-01-01X00:00:00Z"))
                self.assertFalse(validar("2026/01-01T00:00:00Z"))
