import unittest

from pydantic import ValidationError

from app.models.analysis import AnalysisRequest, StemsRequest
from app.services.youtube import clean_youtube_url

CLEAN = "https://www.youtube.com/watch?v=U07lH85sXF4"


class CleanYoutubeUrl(unittest.TestCase):
    def test_every_shape_becomes_the_same_link(self):
        for url in (
            CLEAN,
            CLEAN + "&list=RDU07lH85sXF4&start_radio=1",
            "https://www.youtube.com/watch?list=RDU07lH85sXF4&v=U07lH85sXF4&t=42s",
            "https://www.youtube.com/watch?app=desktop&v=U07lH85sXF4#t=10",
            CLEAN + "?list=RDU07lH85sXF4",
            CLEAN + "/",
            f"  {CLEAN}\n",
            "www.youtube.com/watch?v=U07lH85sXF4",
            "youtube.com/watch?v=U07lH85sXF4",
            "http://m.youtube.com/watch?v=U07lH85sXF4",
            "HTTPS://WWW.YouTube.com/watch?v=U07lH85sXF4",
            "https://music.youtube.com/watch?v=U07lH85sXF4&si=abc",
            "https://youtu.be/U07lH85sXF4?si=abcdefghijk&t=3",
            "https://www.youtube.com/shorts/U07lH85sXF4?feature=share",
            "https://www.youtube.com/live/U07lH85sXF4",
            "https://www.youtube-nocookie.com/embed/U07lH85sXF4",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ" + CLEAN,
            "https://consent.youtube.com/m?continue=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3DU07lH85sXF4%26t%3D1&gl=DE",
        ):
            with self.subTest(url):
                self.assertEqual(clean_youtube_url(url), CLEAN)

    def test_links_without_a_video_are_refused(self):
        for url in (
            "https://www.youtube.com/playlist?list=PL1234567890",
            "https://www.youtube.com/@someband",
            "https://www.youtube.com/watch?v=tooshort",
            "https://www.youtube.com/watch?v=U07lH85sXF4extra",
            "https://www.youtube.com/",
        ):
            with self.subTest(url), self.assertRaises(ValueError):
                clean_youtube_url(url)

    def test_other_sites_are_left_alone(self):
        for url in ("https://vimeo.com/1?list=2", "https://notyoutube.com/watch?v=U07lH85sXF4"):
            self.assertEqual(clean_youtube_url(url), url)

    def test_requests_are_cleaned(self):
        for model in (AnalysisRequest, StemsRequest):
            self.assertEqual(model(youtube_url=CLEAN + "&list=RD1&start_radio=1").youtube_url, CLEAN)
        with self.assertRaises(ValidationError):
            AnalysisRequest(youtube_url="https://www.youtube.com/@someband")


if __name__ == "__main__":
    unittest.main()
