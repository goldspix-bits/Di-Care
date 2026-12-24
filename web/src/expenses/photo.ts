/** Draw a photo again at a readable size. That also drops where it was taken. */
export async function shrink(file: Blob, most = 2000): Promise<Blob> {
  if (!file.type.startsWith("image/")) return file;
  // A small PNG without photo data, such as a screenshot, has nothing to remove.
  if (file.type === "image/png" && file.size < 1_000_000) {
    const text = new TextDecoder("latin1").decode(await file.arrayBuffer());
    if (!text.includes("eXIf") && !text.includes("XML:com.adobe.xmp"))
      return file;
  }
  const picture = await createImageBitmap(file);
  const scale = Math.min(1, most / Math.max(picture.width, picture.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(picture.width * scale);
  canvas.height = Math.round(picture.height * scale);
  canvas
    .getContext("2d")!
    .drawImage(picture, 0, 0, canvas.width, canvas.height);
  picture.close();
  return new Promise((done, fail) =>
    canvas.toBlob(
      (made) => (made ? done(made) : fail(new Error("No picture"))),
      "image/jpeg",
      0.85,
    ),
  );
}
