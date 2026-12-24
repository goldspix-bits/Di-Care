/** Whether white text on this colour has the contrast that WCAG asks for, 4.5 to 1. */
export function readableUnderWhite(colour: string): boolean {
  if (!/^#[0-9a-f]{6}$/.test(colour)) return false;
  const [red, green, blue] = [1, 3, 5].map((at) => {
    const part = parseInt(colour.slice(at, at + 2), 16) / 255;
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 1.05 / (0.2126 * red + 0.7152 * green + 0.0722 * blue + 0.05) >= 4.5;
}

/** Shows a place's name, colour and logo in a header. */
export function dress(
  header: HTMLElement,
  look: { brand_name: string; colour: string; logo?: string | null },
): void {
  const doc = header.ownerDocument;
  header.replaceChildren();
  if (/^#[0-9a-f]{6}$/.test(look.colour))
    header.setAttribute("style", `background:${look.colour};color:#ffffff`);
  if (look.logo && /^[A-Za-z0-9+/=]+$/.test(look.logo)) {
    const picture = doc.createElement("img");
    picture.setAttribute("src", `data:image/png;base64,${look.logo}`);
    // The name beside it says the same.
    picture.setAttribute("alt", "");
    picture.setAttribute(
      "style",
      "height:32px;max-width:160px;vertical-align:middle;margin-right:12px",
    );
    header.appendChild(picture);
  }
  const name = doc.createElement("span");
  name.textContent = look.brand_name;
  header.appendChild(name);
}
