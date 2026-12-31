"""Select ordered pixel coordinates on a portable raster stimulus."""

import base64
import hashlib
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from .decorators import inject_exception
from .exceptions import QuestionCreationValidationError
from .question_base import QuestionBase
from .response_validator_abc import ResponseValidatorABC


class ImagePoint(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    x: float
    y: float


class ImageRegion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    polygons: Annotated[
        list[Annotated[list[ImagePoint], Field(min_length=3)]], Field(min_length=1)
    ]


def _contains(vertices, point):
    """Ray crossing, including points on polygon edges."""
    x, y = point.x, point.y
    inside = False
    for a, b in zip(vertices, vertices[1:] + vertices[:1]):
        dx, dy = b.x - a.x, b.y - a.y
        if (x - a.x) * dy == (y - a.y) * dx and (
            min(a.x, b.x) <= x <= max(a.x, b.x) and min(a.y, b.y) <= y <= max(a.y, b.y)
        ):
            return True
        if (a.y > y) != (b.y > y) and x < a.x + dx * (y - a.y) / dy:
            inside = not inside
    return inside


def image_region_hit(answer, polygons):
    """Test one region in a saved survey rule without interpreting respondent text."""
    if not isinstance(answer, list) or not answer:
        return False
    try:
        points = TypeAdapter(list[ImagePoint]).validate_python(answer)
        shapes = [[ImagePoint(x=x, y=y) for x, y in shape] for shape in polygons]
    except (TypeError, ValueError):
        return False
    return any(_contains(shape, point) for shape in shapes for point in points)


class ImageClickValidator(ResponseValidatorABC):
    required_params = []
    valid_examples = []
    invalid_examples = []


class QuestionImageClick(QuestionBase):
    """Collect an ordered list of {x, y} positions relative to the image's top left."""

    question_type = "image_click"
    _response_model = None
    response_validator_class = ImageClickValidator

    def __init__(
        self,
        question_name: str,
        question_text: str,
        image,
        image_width: int,
        image_height: int,
        max_clicks: int = 1,
        min_clicks: int = 0,
        regions: Optional[list] = None,
        include_comment: bool = True,
        answering_instructions: Optional[str] = None,
        question_presentation: Optional[str] = None,
        required_region_groups: Optional[list[list[int]]] = None,
    ):
        from ..scenarios import FileStore

        for value in (image_width, image_height, max_clicks):
            if type(value) is not int or value < 1:
                raise QuestionCreationValidationError(
                    "Image dimensions and max_clicks must be positive integers."
                )
        if type(min_clicks) is not int or not 0 <= min_clicks <= max_clicks:
            raise QuestionCreationValidationError(
                "min_clicks must be an integer between zero and max_clicks."
            )
        if isinstance(image, FileStore):
            image = {"mime_type": image.mime_type, "base64_string": image.base64_string}
        if not isinstance(image, dict) or image.get("mime_type") not in (
            "image/png",
            "image/jpeg",
            "image/gif",
            "image/webp",
        ):
            raise QuestionCreationValidationError(
                "Provide a PNG, JPEG, GIF or WebP FileStore or embedded image."
            )
        try:
            raw = base64.b64decode(image["base64_string"], validate=True)
        except (ValueError, KeyError, TypeError) as exc:
            raise QuestionCreationValidationError(
                "Image bytes must be supplied as base64."
            ) from exc
        signatures = {
            "image/png": (b"\x89PNG\r\n\x1a\n",),
            "image/jpeg": (b"\xff\xd8\xff",),
            "image/gif": (b"GIF87a", b"GIF89a"),
            "image/webp": (b"RIFF",),
        }
        mime = image["mime_type"]
        if not raw.startswith(signatures[mime]) or (
            mime == "image/webp" and raw[8:12] != b"WEBP"
        ):
            raise QuestionCreationValidationError(
                "Image content does not match its raster format."
            )
        parsed = TypeAdapter(list[ImageRegion]).validate_python(
            [] if regions is None else regions
        )
        self.question_name = question_name
        self.question_text = question_text
        digest = hashlib.sha256(raw).hexdigest()
        if image.get("sha256", digest) != digest:
            raise QuestionCreationValidationError(
                "Image content differs from its saved checksum."
            )
        self._image = {
            "sha256": digest,
            "mime_type": image["mime_type"],
            "base64_string": image["base64_string"],
        }
        self._image_width = image_width
        self._image_height = image_height
        self._max_clicks = max_clicks
        self._min_clicks = min_clicks
        self._regions = [region.model_dump() for region in parsed]
        groups = [] if required_region_groups is None else required_region_groups
        if not isinstance(groups, list) or any(
            not isinstance(group, list)
            or not group
            or any(type(i) is not int or not 0 <= i < len(parsed) for i in group)
            for group in groups
        ):
            raise QuestionCreationValidationError(
                "Each required region group needs one or more valid zero-based region indices."
            )
        if groups:
            self._required_region_groups = [list(group) for group in groups]
            self._min_clicks = max(1, self._min_clicks)
        self.include_comment = include_comment
        self.answering_instructions = answering_instructions
        self.question_presentation = question_presentation

    @property
    def image_width(self):
        return self._image_width

    @property
    def image_height(self):
        return self._image_height

    @property
    def min_clicks(self):
        return self._min_clicks

    @property
    def max_clicks(self):
        return self._max_clicks

    def stimulus_file(self):
        from ..scenarios import FileStore

        mime = self._image["mime_type"]
        return FileStore(
            mime_type=mime,
            base64_string=self._image["base64_string"],
            suffix=mime.split("/")[1],
            binary=True,
            extracted_text="",
        )

    @property
    def required_region_groups(self):
        """Each group requires a hit in at least one of its regions."""
        return [list(group) for group in getattr(self, "_required_region_groups", [])]

    def region_condition(self, index: int) -> str:
        """Build a rule testing one zero-based region on a submitted image click."""
        if type(index) is not int or not 0 <= index < len(self._regions):
            raise ValueError("Choose an existing region index.")
        polygons = [
            [(point["x"], point["y"]) for point in shape]
            for shape in self._regions[index]["polygons"]
        ]
        name = self.question_name
        return (
            f"'{{{{ {name} is defined and {name}.answer is defined and "
            f"({name}.answer | image_region_hit({polygons!r})) }}}}' == 'True'"
        )

    def create_response_model(self):
        class ImageClickResponse(BaseModel):
            answer: list[ImagePoint] = Field(
                min_length=self._min_clicks, max_length=self._max_clicks
            )
            comment: Optional[str] = None
            generated_tokens: Optional[str] = None

            @field_validator("answer")
            @classmethod
            def validate_regions(cls, points):
                for point in points:
                    if not (0 <= point.x < self.image_width and 0 <= point.y < self.image_height):
                        raise ValueError("Select a point inside the image.")
                if self.required_region_groups:
                    hits = self.region_hits(points)
                    if any(
                        not any(hits[i] for i in group)
                        for group in self.required_region_groups
                    ):
                        raise ValueError(
                            "Check your selections on the image and try again."
                        )
                return points

        return ImageClickResponse

    def region_hits(self, answer):
        """Return one Boolean per authored region, preserving region order and overlap."""
        points = TypeAdapter(list[ImagePoint]).validate_python(answer)
        regions = TypeAdapter(list[ImageRegion]).validate_python(self._regions)
        return [
            any(
                _contains(polygon, point)
                for point in points
                for polygon in region.polygons
            )
            for region in regions
        ]

    def _simulate_answer(self, human_readable=False):
        if self.required_region_groups:
            points = []
            for group in self.required_region_groups:
                hits = self.region_hits(points)
                if not any(hits[index] for index in group):
                    # The first vertex is on the boundary of a required region.
                    points.append(dict(self._regions[group[0]]["polygons"][0][0]))
            while len(points) < self.min_clicks:
                points.append(dict(points[-1]))
            return {"answer": self.response_model(answer=points).model_dump()["answer"]}
        return {
            "answer": [
                {"x": self._image_width / 2, "y": self._image_height / 2}
                for _ in range(max(1, self._min_clicks))
            ]
        }

    def _markdown_answer(self, view):
        if self._min_clicks == self._max_clicks and self._min_clicks > 1:
            return f"Select exactly {self._max_clicks} positions on the image."
        return f"Select up to {self._max_clicks} positions on the image."

    @property
    def question_html_content(self):
        return (
            f'<img src="data:{self._image["mime_type"]};base64,{self._image["base64_string"]}" '
            f'width="{self._image_width}" height="{self._image_height}" alt="Image stimulus">'
        )

    @classmethod
    @inject_exception
    def example(cls):
        return cls(
            "location",
            "Select a position on this image.",
            {
                "mime_type": "image/png",
                "base64_string": "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGNgYGD4//8/0////xkYGAAp8gX9PrPXDAAAAABJRU5ErkJggg==",
            },
            image_width=2,
            image_height=2,
        )
