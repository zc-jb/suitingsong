[app]
# 应用名称与包名
title = 随身听
package.name = suitingsong
package.domain = org.suitingsong

# 源码目录
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,ttf,otf

version = 0.2.0

# Android 使用系统 MediaPlayer；在线播放需要 requests
requirements = python3,kivy,requests

orientation = portrait
fullscreen = 0

icon.filename = %(source.dir)s/assets/icon.png
presplash.filename = %(source.dir)s/assets/presplash.png
android.presplash_color = #0E1117

# 读取手机里的音乐文件 + 联网听在线曲库
android.permissions = READ_EXTERNAL_STORAGE,READ_MEDIA_AUDIO,WAKE_LOCK,INTERNET

android.api = 34
android.minapi = 24
android.ndk_api = 24
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True
android.allow_backup = True

[buildozer]
log_level = 2
warn_on_root = 1
