from PIL import Image, ImageDraw

im = Image.new("RGBA", (512, 512))
d = ImageDraw.Draw(im)
d.rounded_rectangle((0, 0, 511, 511), radius=126, fill="#5948ea")
d.polygon(
    [(86, 228), (426, 86), (295, 426), (232, 289), (354, 158), (202, 266)], fill="white"
)
d.polygon([(140, 315), (193, 336), (103, 399)], fill="#7ef2dc")
im.resize((256, 256), Image.Resampling.LANCZOS).save("src-tauri/icons/icon.png")
im.save(
    "src-tauri/icons/icon.ico", sizes=[(i, i) for i in (16, 24, 32, 48, 64, 128, 256)]
)
