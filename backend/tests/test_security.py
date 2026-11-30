import unittest
from app.security import hash_password, make_token, read_token, verify_password


class Security(unittest.TestCase):
    def test_password_hashing(self):
        h = hash_password("correct horse battery")
        self.assertTrue(verify_password("correct horse battery", h))
        self.assertFalse(verify_password("wrong", h))
        self.assertNotEqual(h, hash_password("correct horse battery"))  # salted
        self.assertFalse(verify_password("x", "not-a-hash"))

    def test_token_roundtrip_tamper_expiry(self):
        t = make_token("s3cret", "a@b.com", ttl=60, now=1000)
        self.assertEqual(read_token("s3cret", t, now=1030), "a@b.com")
        self.assertIsNone(read_token("s3cret", t, now=1100))          # expired
        self.assertIsNone(read_token("other", t, now=1030))           # wrong key
        body, sig = t.split(".")
        self.assertIsNone(read_token("s3cret", body[:-2] + "xx." + sig, now=1030))  # tampered
        self.assertIsNone(read_token("s3cret", "garbage", now=1030))


if __name__ == "__main__":
    unittest.main()
