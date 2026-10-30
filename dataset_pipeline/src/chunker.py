import re

MIN_CHUNK_LENGTH = 50


def split_into_chunks(text, chunk_size=1000, overlap=150):
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be between 0 and chunk_size")

    text = text.strip()
    if not text:
        return []

    paragraphs = re.split(r"\n\s*\n", text)
    chunks = []
    current = ""

    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue

        while len(paragraph) > chunk_size:
            if current:
                chunks.append(current)
                current = ""

            chunks.append(paragraph[:chunk_size].strip())
            paragraph = paragraph[chunk_size - overlap:].strip()

        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph

        if len(candidate) <= chunk_size:
            current = candidate
        else:
            if current:
                chunks.append(current)

            prefix = current[-overlap:] if overlap and current else ""
            current = f"{prefix}\n{paragraph}".strip()

            if len(current) > chunk_size:
                cut = current[-chunk_size:]
                space = cut.find(" ")
                current = cut[space + 1:] if space != -1 else cut

    if current:
        chunks.append(current)

    return [chunk for chunk in chunks if chunk.strip()]


def chunk_document(document, chunk_size=1000, overlap=150):
    text = document["text"]
    heading_matches = list(re.finditer(r"(?m)^(#{1,6})\s+(.+)$", text))

    if not heading_matches:
        sections = [(document.get("title", ""), text)]
    else:
        sections = []
        for index, match in enumerate(heading_matches):
            start = match.start()
            end = (
                heading_matches[index + 1].start()
                if index + 1 < len(heading_matches)
                else len(text)
            )
            sections.append((match.group(2).strip(), text[start:end].strip()))

    results = []

    for heading, section_text in sections:
        for chunk in split_into_chunks(section_text, chunk_size, overlap):
            results.append({
                "heading": heading or document.get("title", ""),
                "text": chunk
            })

    # Merge tiny chunks into the next chunk so heading-only entries
    # do not become standalone records with poor embedding quality.
    merged = []
    carry = ""
    carry_heading = ""

    for item in results:
        text_without_headings = re.sub(r"(?m)^#{1,6}\s+.+$", "", item["text"]).strip()

        if len(text_without_headings) < MIN_CHUNK_LENGTH:
            carry = f"{carry}\n\n{item['text']}".strip() if carry else item["text"]
            carry_heading = carry_heading or item["heading"]
        else:
            if carry:
                combined = f"{carry}\n\n{item['text']}".strip()
                if len(combined) <= chunk_size:
                    merged.append({
                        "heading": carry_heading or item["heading"],
                        "text": combined
                    })
                else:
                    # Too big to merge: keep both so no text is cut off.
                    merged.append({"heading": carry_heading or item["heading"], "text": carry})
                    merged.append(item)
                carry = ""
                carry_heading = ""
            else:
                merged.append(item)

    if carry:
        if merged:
            last = merged[-1]
            combined = f"{last['text']}\n\n{carry}".strip()
            if len(combined) <= chunk_size:
                merged[-1] = {"heading": last["heading"], "text": combined}
            else:
                merged.append({"heading": carry_heading, "text": carry})
        else:
            merged.append({"heading": carry_heading, "text": carry})

    return merged
