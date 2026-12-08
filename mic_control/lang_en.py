"""English texts: the Russian text in the code -> the English one. tests/check_i18n.py checks that
every text the code passes to _() is here and that nothing here is unused."""

EN = {
    # Window, tabs, panel
    "Микрофон": "Microphone",
    "Наушники": "Headphones",
    "Обработка": "Processing",
    "Главное меню": "Main Menu",
    "Настройки": "Preferences",
    "Выйти": "Quit",
    "Вход": "Input",
    "После обработки": "Processed",
    "Уровень: {name}": "Level: {name}",
    "выключен": "muted",
    "тишина": "silence",
    "Mic Control (индикатор)": "Mic Control (meter)",
    "дБ": "dB",
    "мс": "ms",
    "с": "s",
    "Гц": "Hz",
    "Нет микрофона": "No microphone",
    "Выключен": "Muted",
    "Включён": "On",
    "Включить микрофон": "Unmute the microphone",
    "Выключить микрофон": "Mute the microphone",
    "Включить звук": "Unmute",
    "Выключить звук в системе": "Mute in the system",
    "Выключен кнопкой на самом микрофоне — включите его там же":
        "Muted with the button on the microphone — unmute it there",
    "Звук выключен в системе, а не на самом микрофоне. Нажмите кнопку, чтобы включить":
        "The sound is muted in the system, not on the microphone. Press the button to unmute",
    "Микрофон не подключён": "Microphone not connected",

    # Banner
    "Микрофон не найден. Подключите его — окно подхватит сам":
        "Microphone not found. Plug it in — the window will pick it up",
    "Нет доступа к управлению микрофоном по USB. Выполните команду в терминале один раз":
        "No access to control the microphone over USB. Run the command in a terminal once",
    "Скопировать команду": "Copy Command",
    "Управление микрофоном занято другой программой — закройте её":
        "Another program is controlling the microphone — close it",
    "Микрофон в служебном режиме — переподключите его": "The microphone is in service mode — plug it in again",
    "Нет связи с микрофоном: {error}": "No link to the microphone: {error}",
    "Команда скопирована — вставьте её в терминал, она спросит пароль":
        "Command copied — paste it into a terminal, it will ask for your password",

    # Tab "Microphone"
    "На микрофоне": "On the Microphone",
    "Нет связи с самим микрофоном": "No link to the microphone itself",
    "Чувствительность": "Gain",
    "Двигается вместе с регулятором на микрофоне": "Moves together with the knob on the microphone",
    "Пресет микрофона": "Microphone preset",
    "Встроенная обработка самого микрофона": "The microphone's own built-in processing",
    "Пресет {n}": "Preset {n}",
    "Возвращать настройки после сброса": "Restore settings after a reset",
    "Без питания микрофон забывает чувствительность, пресет и наушники":
        "Without power the microphone forgets its gain, preset and headphone settings",
    "Настройки микрофона восстановлены": "Microphone settings restored",
    "Отменить": "Undo",
    "В компьютере": "In the Computer",
    "Усиление": "Boost",
    "Если чувствительности не хватает. 100 % — без изменений": "If the gain is not enough. 100% leaves it as it is",

    # Tab "Headphones"
    "Наушники в микрофоне": "Headphones on the Microphone",
    "Подключённые к разъёму на микрофоне: себя в них слышно без задержки":
        "Plugged into the microphone's jack: you hear yourself in them with no delay",
    "Громкость": "Volume",
    "Выключить наушники": "Mute headphones",
    "Баланс": "Balance",
    "Баланс: себя или звук компьютера": "Balance: yourself or the computer's sound",
    "Себя": "You",
    "Компьютер": "Computer",
    "Себя {me} %, компьютер {pc} %": "You {me}%, computer {pc}%",
    "Через компьютер": "Through the Computer",
    "В любых наушниках, подключённых к компьютеру. Есть задержка, в Bluetooth — заметная":
        "In any headphones connected to the computer. There is a delay, a noticeable one over Bluetooth",
    "Слышать себя": "Hear yourself",
    "Что слышать": "What to hear",
    "Без обработки": "No processing",
    "С обработкой": "Processed",
    "С эффектами": "With effects",
    "Mic Control: прослушивание": "Mic Control: monitoring",
    "Не удалось запустить pw-loopback": "Could not start pw-loopback",

    # Tab "Processing"
    "Микрофон с обработкой": "Processed Microphone",
    "Программы видят его как «Микрофон (обработка)» — выберите его в Zoom, OBS, Discord. "
    "Работает и при закрытом окне":
        "Programs see it as “Microphone (processed)” — choose it in Zoom, OBS, Discord. "
        "Works with the window closed too",
    "Обработка звука": "Sound processing",
    "Микрофон по умолчанию": "Default microphone",
    "Программы сами возьмут обработанный звук": "Programs take the processed sound by themselves",
    "Пресет обработки": "Processing preset",
    "Сохранить настройки как пресет": "Save the settings as a preset",
    "Удалить пресет": "Delete preset",
    "Голос": "Voice",
    "Стрим": "Streaming",
    "Тихое помещение": "Quiet room",
    "Шумное помещение": "Noisy room",
    "Свои настройки": "Custom",
    "Сохранить пресет": "Save Preset",
    "Текущие настройки обработки сохранятся под этим именем.":
        "The current processing settings will be saved under this name.",
    "Например, «Подкаст»": "For example, “Podcast”",
    "Отмена": "Cancel",
    "Сохранить": "Save",
    "Имя пресета не задано": "The preset has no name",
    "Это имя занято встроенным пресетом": "A built-in preset already has this name",
    "Пресет «{name}» сохранён": "Preset “{name}” saved",
    "Пресет «{name}» удалён": "Preset “{name}” deleted",
    "Обработка голоса": "Voice Processing",
    "Шумоподавление": "Noise suppression",
    "Убирает фон и звук из колонок (WebRTC). Вместе с «Слышать себя» может глушить голос":
        "Removes background noise and the sound from speakers (WebRTC). Together with “Hear yourself” "
        "it can muffle the voice",
    "Срез низких частот": "Low cut",
    "Убирает гул, стук и дыхание в микрофон": "Removes hum, knocks and breathing into the microphone",
    "Частота среза": "Cutoff frequency",
    "Шумовой гейт": "Noise gate",
    "Глушит тихий фон в паузах между словами": "Silences quiet background noise between words",
    "Порог": "Threshold",
    "Тише порога — считается фоном": "Anything quieter counts as background",
    "Подавление фона": "Background reduction",
    "Компрессор": "Compressor",
    "Выравнивает громкость тихой и громкой речи": "Evens out quiet and loud speech",
    "Степень сжатия": "Ratio",
    "Усиление после сжатия": "Makeup gain",
    "Эквалайзер": "Equalizer",
    "Тембр голоса": "Tone of the voice",
    "Низкие (150 Гц)": "Lows (150 Hz)",
    "Разборчивость (3 кГц)": "Clarity (3 kHz)",
    "Воздух (8 кГц)": "Air (8 kHz)",
    "Громкость на выходе": "Output volume",
    "Ограничитель": "Limiter",
    "Не даёт звуку перегружаться и хрипеть": "Keeps the sound from clipping and crackling",
    "Эффекты": "Effects",
    "Только во втором микрофоне — «Микрофон (с эффектами)». Выберите его в той программе, "
    "где нужны эффекты; обычный «Микрофон (обработка)» остаётся без них":
        "Only in the second microphone, “Microphone (with effects)”. Choose it in the program that needs "
        "the effects; the usual “Microphone (processed)” stays without them",
    "Изменение голоса": "Voice changer",
    "Девушка, робот или брутальный голос": "Female, robot or gruff voice",
    "Девушка": "Female",
    "Робот": "Robot",
    "Брутальный": "Gruff",
    "Сила эффекта": "Strength",
    "Эхо": "Echo",
    "Повторяет голос с задержкой": "Repeats your voice after a delay",
    "Задержка": "Delay",
    "Повторы": "Repeats",
    "Чем больше, тем дольше звучит эхо": "The more, the longer the echo lasts",
    "Громкость эха": "Echo volume",
    "Реверберация": "Reverb",
    "Объём, как будто вы говорите в зале": "Space, as if you were speaking in a hall",
    "Длительность": "Duration",
    "Комната — до 1 с, зал — 2 с, собор — 4 с": "Room — up to 1 s, hall — 2 s, cathedral — 4 s",
    "Громкость отзвука": "Reverb volume",
    "Послушать": "Listen",
    "В наушниках самого микрофона эффектов нет — они слышны только через компьютер, с задержкой":
        "The microphone's own headphones don't get the effects — they are heard only through the computer, "
        "with a delay",
    "Включено «Слышать себя» с эффектами. Выключить — на вкладке «Наушники»":
        "“Hear yourself” is on, with effects. Turn it off on the Headphones tab",
    "Дополнительно": "Advanced",
    "Каналы микрофона": "Microphone channels",
    "У Revelator голос только в левом канале. Пресеты этот выбор не меняют":
        "The Revelator has the voice in the left channel only. Presets don't change this choice",
    "Оба (левый + правый)": "Both (left + right)",
    "Только левый": "Left only",
    "Только правый": "Right only",

    # Preferences, panel icon, start at login
    "Язык": "Language",
    "Язык интерфейса": "Interface language",
    "Окно откроется заново на выбранном языке. Названия виртуальных микрофонов тоже сменятся":
        "The window reopens in the chosen language. The virtual microphones get new names too",
    "Запуск и значок": "Startup and Top Bar Icon",
    "Значок в верхней панели": "Icon in the top bar",
    "Показывает, включён ли микрофон. Закрытое окно остаётся значком, выйти можно из его меню":
        "Shows whether the microphone is on. A closed window stays there as the icon; quit from its menu",
    "Панель не показывает значки приложений: в GNOME для этого нужно расширение AppIndicator. "
    "Пока его нет, закрытие окна завершает приложение":
        "The top bar doesn't show app icons: GNOME needs the AppIndicator extension for that. "
        "Until it is there, closing the window quits the app",
    "Уровень на экране": "On-screen level",
    "Изменения ручкой на микрофоне на 3 секунды видны под значком в панели":
        "Changes made with the knob on the microphone show under the top bar icon for 3 seconds",
    "Расширение GNOME «Mic Control OSD» выключено. Включите его в приложении «Расширения»":
        "The GNOME extension “Mic Control OSD” is off. Turn it on in the Extensions app",
    "Расширение GNOME «Mic Control OSD» не запустилось в этой версии GNOME":
        "The GNOME extension “Mic Control OSD” didn't start in this GNOME version",
    "Нужно расширение GNOME «Mic Control OSD». Оно ставится вместе с приложением "
    "и заработает после нового входа в систему":
        "Needs the GNOME extension “Mic Control OSD”. It is installed with the app "
        "and starts working after you log in again",
    "Работает только в GNOME": "Works in GNOME only",
    "Запускать при входе в систему": "Start at login",
    "Без окна — сразу значком в панели": "Without the window — straight to the icon in the top bar",
    "Окно откроется само": "The window opens by itself",
    "Не удалось изменить автозапуск: {error}": "Could not change start at login: {error}",
    "Микрофон включён": "Microphone on",
    "Микрофон выключен": "Microphone muted",
    "Выключен кнопкой на микрофоне": "Muted with the button on the microphone",
    "Открыть окно": "Open Window",
    "Запуститься без окна, значком в панели": "Start without the window, as an icon in the top bar",
    "Микрофон работает в фоне": "Microphone keeps running",
    "Значок в верхней панели показывает, включён ли микрофон. Его меню открывает окно и завершает приложение":
        "The icon in the top bar shows whether the microphone is on. Its menu opens the window and quits the app",

    # Desktop entries
    "Настройки микрофона": "Microphone Settings",
    "Громкость, прослушивание и обработка звука микрофона": "Volume, monitoring and sound processing for your microphone",

    # Names other programs see (the processing service)
    "Mic Control: шумоподавление (служебный)": "Mic Control: noise suppression (internal)",
    "Mic Control: обработка": "Mic Control: processing",
    "Микрофон (обработка)": "Microphone (processed)",
    "Mic Control: эффекты": "Mic Control: effects",
    "Микрофон (с эффектами)": "Microphone (with effects)",

    # The link to the mic (revelator.py)
    "Revelator Dynamic не найден": "Revelator Dynamic not found",
    "микрофон в служебном режиме — переподключите его": "the microphone is in service mode — plug it in again",
    "интерфейс управления занят драйвером системы": "the control interface is taken by a system driver",
    "нет доступа к USB-устройству": "no access to the USB device",
    "не удалось открыть: {error}": "could not open: {error}",
    "микрофоном управляет другая программа": "another program is controlling the microphone",
    "неизвестная версия протокола ({version})": "unknown protocol version ({version})",
    "микрофон не отвечает, переподключаюсь": "the microphone does not respond, reconnecting",
    "Revelator Dynamic отключён": "Revelator Dynamic disconnected",
}
