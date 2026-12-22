from pathlib import Path

import numpy as np
import torch
from django.core.exceptions import ImproperlyConfigured
from PIL import Image, ImageOps
from spandrel import ImageModelDescriptor, ModelLoader

from ai.providers.base import UpscaleProviderError

WEIGHTS_URL = (
    "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/"
    "RealESRGAN_x4plus.pth"
)
WEIGHTS_SHA256 = "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1"
TILE = 512
OVERLAP = 32


class RealEsrganProvider:
    """Runs Real-ESRGAN x4plus on this machine's NVIDIA GPU in half precision.

    The weights are downloaded once into torch's hub cache and checked against
    WEIGHTS_SHA256. A photo is enlarged in overlapping tiles of TILE pixels, so the
    GPU memory the model takes does not grow with the photo; main memory holds the
    enlarged photo whole. One photo at a time: the instance is not safe to call from
    several threads.
    """

    name = "real-esrgan-x4plus"

    def __init__(self) -> None:
        if not torch.cuda.is_available():
            raise ImproperlyConfigured(
                "RealEsrganProvider needs an NVIDIA GPU that torch can use."
            )
        weights = Path(torch.hub.get_dir()) / "checkpoints" / Path(WEIGHTS_URL).name
        if not weights.exists():
            weights.parent.mkdir(parents=True, exist_ok=True)
            torch.hub.download_url_to_file(
                WEIGHTS_URL, str(weights), hash_prefix=WEIGHTS_SHA256
            )
        model = ModelLoader(device="cuda").load_from_file(weights)
        if not isinstance(model, ImageModelDescriptor):
            raise ImproperlyConfigured(f"{weights} is not an image upscaling model.")
        self.model = model.to(torch.float16).eval()

    def upscale(self, *, image: Image.Image, long_edge: int) -> Image.Image:
        """Enlarge the photo four times on the GPU, then resize it to long_edge.

        Raises:
            UpscaleProviderError: when the GPU runs out of memory or the model fails.
        """
        try:
            enlarged = self._enlarge(image=image)
        except RuntimeError as exc:
            raise UpscaleProviderError(f"{type(exc).__name__}: {exc}") from exc
        return ImageOps.contain(
            enlarged, (long_edge, long_edge), Image.Resampling.LANCZOS
        )

    @torch.inference_mode()
    def _enlarge(self, *, image: Image.Image) -> Image.Image:
        """Return the photo at the model's scale, blended from overlapping tiles."""
        scale = self.model.scale
        pixels = torch.from_numpy(np.array(image.convert("RGB")))
        pixels = pixels.permute(2, 0, 1).unsqueeze(0).to("cuda", torch.float16) / 255
        height, width = pixels.shape[2:]
        total = torch.zeros(1, 3, height * scale, width * scale)
        weight = torch.zeros(1, 1, height * scale, width * scale)
        tops, lefts = _tile_starts(height), _tile_starts(width)
        for top in tops:
            for left in lefts:
                tile = self.model(pixels[:, :, top : top + TILE, left : left + TILE])
                tile = tile.float().cpu()
                rows = _blend_weights(
                    tile.shape[2], scale, top > tops[0], top < tops[-1]
                )
                columns = _blend_weights(
                    tile.shape[3], scale, left > lefts[0], left < lefts[-1]
                )
                mask = rows[:, None] * columns[None, :]
                box = (
                    ...,
                    slice(top * scale, top * scale + tile.shape[2]),
                    slice(left * scale, left * scale + tile.shape[3]),
                )
                total[box] += tile * mask
                weight[box] += mask
        result = (total / weight).squeeze(0).permute(1, 2, 0)
        return Image.fromarray(result.mul(255).add(0.5).clamp(0, 255).byte().numpy())


def _tile_starts(length: int) -> list[int]:
    """Return where each tile starts along a side of length pixels."""
    if length <= TILE:
        return [0]
    return [*range(0, length - TILE, TILE - OVERLAP), length - TILE]


def _blend_weights(
    size: int, scale: int, fades_in: bool, fades_out: bool
) -> torch.Tensor:
    """Return weights along an enlarged tile side that fade where a neighbour is."""
    weights = torch.ones(size)
    ramp = torch.linspace(0, 1, OVERLAP * scale + 2)[1:-1]
    if fades_in:
        weights[: ramp.numel()] = ramp
    if fades_out:
        weights[-ramp.numel() :] = ramp.flip(0)
    return weights
