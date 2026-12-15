from PIL import Image

img = Image.open("icon.png").convert("RGBA")
px = img.getdata()
# 圆角外的白色背景 → 透明
img.putdata([(r, g, b, 0) if (r > 240 and g > 240 and b > 240) else (r, g, b, a)
             for r, g, b, a in px])
img.save("icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                            (64, 64), (128, 128), (256, 256)])
print("icon.ico 已生成")