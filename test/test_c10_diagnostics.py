import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from c10_diagnostics import api_resultaten, veilig_api_bericht


class DiagnosticsTest(unittest.TestCase):
    def test_bekende_meldingen_blijven_leesbaar(self):
        self.assertEqual(veilig_api_bericht("Token is invalid"), "token is invalid")
        self.assertEqual(
            veilig_api_bericht("Username or password error"),
            "credentials geweigerd",
        )
        self.assertEqual(
            veilig_api_bericht("Refresh token is invalid"),
            "refresh token geweigerd",
        )

    def test_onbekende_gevoelige_melding_wordt_gecategoriseerd_zonder_raw_text(self):
        geheim = "GEHEIM-NIET-LOGGEN-1234567890"
        melding = veilig_api_bericht(f"token {geheim} en VIN {geheim}")
        self.assertEqual(melding, "token geweigerd")
        self.assertNotIn(geheim, melding)
        self.assertEqual(
            veilig_api_bericht(geheim),
            "API-melding niet veilig te tonen",
        )

    def test_api_metadata_bevat_alleen_label_nummers_en_veilige_categorie(self):
        geheim = "GEHEIM-NIET-LOGGEN-1234567890"
        client = SimpleNamespace(last_api_results={
            "login": {
                "http_status": 200,
                "code": 10001,
                "message": "Username or password error",
            },
            "token refresh": {
                "http_status": 401,
                "code": 40,
                "message": f"refreshToken={geheim}",
            },
            "ongeldig<label>": {
                "http_status": "401",
                "code": "geheim",
                "message": geheim,
            },
        })
        resultaat = api_resultaten(client)
        self.assertEqual(resultaat["login"], {
            "httpStatus": 200,
            "code": 10001,
            "message": "credentials geweigerd",
        })
        self.assertEqual(resultaat["token refresh"]["httpStatus"], 401)
        self.assertEqual(resultaat["token refresh"]["code"], 40)
        self.assertEqual(
            resultaat["token refresh"]["message"],
            "refresh token geweigerd",
        )
        self.assertEqual(resultaat["onbekend"]["httpStatus"], None)
        self.assertEqual(resultaat["onbekend"]["code"], None)
        self.assertNotIn(geheim, str(resultaat))


if __name__ == "__main__":
    unittest.main()
