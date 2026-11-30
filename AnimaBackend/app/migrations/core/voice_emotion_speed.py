"""声音:每条参考音频自己的语速(11-18,一卡多人 demo 里用户要「方便根据参考音频调节」)。空 = 跟整个声音的语速"""

from app.migrations.sqlite_util import add_columns_step

STEP = add_columns_step(
    "core.2026_11_voice_emotion_speed",
    "声音:每条参考单独的语速",
    [("voice_emotions", "speed", "FLOAT")],
)
