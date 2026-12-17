"""Offline checks for binary FileTree entries selected by a rendered question."""

from .services.message_builder import MessageBuilder


_IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}


def validate_file_tree_inputs(model, references):
    tree_files = [
        (position, path, file)
        for position, ((source, _, path), file) in enumerate(
            references.items(), start=1
        )
        if source == "tree"
    ]
    if not tree_files:
        return

    service = model._inference_service_
    if service == "test":
        return  # The local test callback accepts the FileStores directly.

    from ..language_models import Model

    registry = Model.get_inference_service_registry()
    info = registry.cached_model_info(service, model.model)
    vision = info.get("works_with_images") if info else None
    builder = MessageBuilder(model=model.model)
    attachment_count = len(references)
    for position, path, file in tree_files:
        mime = file.mime_type
        supported = mime in _IMAGE_TYPES or mime == "application/pdf"
        if service == "google":
            supported = (
                supported
                or mime.startswith(("audio/", "video/", "text/"))
                or mime in {"image/heic", "image/heif"}
            )
        elif service == "bedrock":
            supported = file.suffix.lower() in {
                "jpg",
                "jpeg",
                "png",
                "gif",
                "webp",
                "pdf",
                "txt",
                "doc",
                "docx",
            }
        elif service == "perplexity":
            # The adapter sends only the first file and declares it image/jpeg.
            supported = attachment_count == 1 and mime == "image/jpeg"
        elif service in {"mistral", "persimmon"}:
            supported = False
        elif service not in {"azure", "openai_v2", "xai_responses"}:
            # MessageBuilder-based adapters and Anthropic also consume document
            # and text FileStores using their existing decoding paths.
            supported = (
                supported or builder._is_docx_file(file) or builder._is_text_file(file)
            )

        if builder._text_only_reasoning_model or (
            mime.startswith("image/") and vision is False
        ):
            supported = False
        if not supported:
            raise ValueError(
                f"Cannot send FileTree entry {path!r} ({mime}, attachment {position}) "
                f"to {service}/{model.model}. Choose a compatible model or omit this file."
            )
