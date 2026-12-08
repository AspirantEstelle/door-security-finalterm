# 방문 주변 방범 카메라

YOLOv5가 지정 구역 안에서 사람을 발견하면 엣지가 대표 사진과 출현 전후 영상을 한 사건으로 저장합니다. 같은 계정으로 Django 웹이나 Android 앱에 로그인하면 사건을 최신순으로 보고 영상을 재생할 수 있습니다.

## 1. 서버 실행

아래 명령은 Windows PowerShell 기준입니다. 서버와 엣지에는 각각 Python 3.12 가상환경을 사용합니다. `py -3.12` 대신 설치한 Python 3.12 실행 파일 경로를 사용해도 됩니다. 각 터미널은 `FinalTerm` 폴더에서 시작합니다.

```powershell
cd Service_System
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:DJANGO_DEBUG = '1'
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py createsuperuser
.\.venv\Scripts\python manage.py runserver 127.0.0.1:8000
```

브라우저에서 [내 사건](http://127.0.0.1:8000/events/)을 엽니다. 계정을 하나로 시험하려면 방금 만든 계정을 엣지와 앱에도 입력합니다. 별도의 일반 계정은 [사용자 관리](http://127.0.0.1:8000/admin/auth/user/add/)에서 만들 수 있습니다. [공개 사진 블로그](http://127.0.0.1:8000/)에서는 일반 사진 게시물을 작성하고 수정합니다.

## 2. 카메라 또는 녹화 파일 연결

두 번째 PowerShell에서 실행합니다. 아래는 CPU용 설치 방법입니다. 가중치는 공식 YOLOv5s v7.0 파일을 사용하며, 다운로드 스크립트는 기존 파일이 있으면 SHA-256을 확인합니다.

```powershell
cd Edge_System
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python download_model.py
$env:PHOTOBLOG_SERVER = 'http://127.0.0.1:8000'
$account = Get-Credential -Message 'Django에 만든 사용자 이름과 비밀번호를 입력하세요'
$env:PHOTOBLOG_USERNAME = $account.UserName
$env:PHOTOBLOG_PASSWORD = $account.GetNetworkCredential().Password
.\.venv\Scripts\python detect_intrusion.py --source 0 --view --start-disarmed --zone 0.2 0.1 0.85 1.0
```

미리보기에서 사각형이 출입구를 덮는지 확인하고 **Space**로 방범 모드를 켭니다. 다시 누르면 현재 사건을 마감합니다. **Q** 또는 **Esc**로 종료합니다. `--zone`은 영상 너비·높이를 1로 본 **왼쪽, 위, 오른쪽, 아래** 좌표입니다. 발밑 점이 경계에 닿으면 구역에 들어온 것으로 판정하므로, 발이 화면 맨 아래에 걸쳐 찍히는 구도에서는 아래 좌표를 `1.0`으로 둡니다. 기본 대상은 `person`이며 `--target`, `--zone-name`, `--title-prefix`로 대상·구역명·제목 접두사를 바꿀 수 있습니다.

웹캠 없이 같은 입력을 반복할 수 있습니다. 아래 파일 경로와 촬영 시작 시각을 실제 값으로 바꿉니다. `--recorded-at`을 생략하면 실행 시각을 영상의 시작 시각으로 사용합니다.

```powershell
.\.venv\Scripts\python detect_intrusion.py --source .\door.mp4 --recorded-at 2026-11-23T10:00:00+09:00 --zone 0.2 0.1 0.85 1.0
```

서버 없이 녹화하려면 같은 명령에 `--queue-only`를 붙입니다. 서버 주소와 사용자 이름으로 대기열을 구분하므로 나중에 같은 값으로 전송해야 합니다. `status`로 상태를 확인하고 `drain`으로 전송 시각이 된 항목을 보냅니다. 로그인 정보 등을 수정한 뒤 즉시 다시 시도하려면 `retry`를 사용합니다.

```powershell
.\.venv\Scripts\python edge_outbox.py status
.\.venv\Scripts\python edge_outbox.py drain
.\.venv\Scripts\python edge_outbox.py retry
```

## 3. Android에서 확인

Android 11 이상 기기에서 실행합니다. 제공된 설치 파일은 `Client_System/door-events-debug.apk`이며, USB 디버깅으로 연결한 기기에는 `adb install -r door-events-debug.apk`로 설치할 수 있습니다. 소스에서 다시 빌드하려면 Android Studio에서 **Client_System**을 엽니다. 빌드에는 Android SDK 35와 JDK 17 이상이 필요하며, 명령줄에서는 해당 폴더에서 `.\gradlew.bat assembleDebug`를 실행합니다.

| 접속 환경 | 로그인 화면에 입력할 서버 주소 |
|---|---|
| Android Studio 에뮬레이터에서 PC 서버에 접속 | `http://10.0.2.2:8000` |
| USB 디버깅으로 연결한 기기에서 PC 서버에 접속 | PC에서 `adb reverse tcp:8000 tcp:8000` 실행 후 `http://127.0.0.1:8000` |
| 배포 서버 | 실제 서비스의 `https://` 주소 |

로그인한 뒤 **전체** 또는 **10초 이상 감지**를 선택합니다. 사진을 누르면 사건 상세가 열리고 그 영상이 재생됩니다. **다시 재생**으로 처음부터 볼 수 있습니다. 필터는 정수 밀리초로 저장한 누적 감지 시간을 비교합니다. 웹과 앱에서 같은 제목·최초 감지 시각으로 사건을 찾을 수 있습니다.

## 구조와 테스트

| 변경할 동작 | 시작할 파일 | 테스트 지점 |
|---|---|---|
| 구역·사건 시작과 끝·감지 시간 | `Edge_System/event_recorder.py`의 `Zone`, `EventRecorder` | 시각과 유효 감지 여부를 직접 넣고 사건 수와 시간을 확인 |
| 실제 카메라·파일 입력과 검출 | `Edge_System/detect_intrusion.py`, `yolo_detector.py` | 같은 영상과 `--recorded-at`으로 재실행 |
| JPEG·MP4 생성과 재생 길이 | `Edge_System/event_media.py`의 `MediaWriter` | 생성된 클립을 다시 열어 첫·마지막 프레임과 길이를 확인 |
| 재시작·재전송 | `Edge_System/edge_outbox.py`의 `Outbox`, `Uploader` | 임시 대기열과 대체 HTTP 세션으로 응답 유실을 재현 |
| 소유권·등록·보관·파일 요청 | `Service_System/events/`의 `views.py`, `storage.py`, `media.py` | Django 테스트에서 계정·시각·업로드 파일 교체 |
| 앱 화면·서버 연결 | `Client_System/app/src/main/java/com/example/photoviewer/`의 `MainActivity.java`, `FeedClient.java` | 로그인·필터·상세·로그아웃을 같은 서버에서 확인 |

엣지를 설치한 터미널에서 다음 명령을 실행합니다. 상태 전이 테스트만 실행하는 첫 번째 명령은 표준 라이브러리만 사용하므로 카메라·모델·서버 설치 전에도 실행할 수 있습니다.

```powershell
# Edge_System
python -m unittest discover -s tests -p test_event_recorder.py -v
.\.venv\Scripts\python -m unittest discover -s tests -v
```

```powershell
# Service_System
$env:DJANGO_DEBUG = '1'
.\.venv\Scripts\python manage.py test blog events
```

시간 규칙은 첫 미검출 프레임부터 연속 5초가 지나면 사건을 마감하는 것입니다. 정확히 그 시각에 재등장하면 새 UUID를 발급합니다. 예를 들어 10~14초와 16~20초에 사람이 보이면 감지 시간은 8초입니다. 사전·사후 영상이 충분하면 5~25초 영상 한 건이 저장됩니다.

### 검증 결과

Windows와 Python 3.12에서 엣지 테스트 12개, PythonAnywhere(Python 3.13) 및 로컬에서 Django 테스트 41개가 통과했습니다. 자동화 테스트에 더해 본인 촬영 방문 출입 영상 3종과 PythonAnywhere·Android 실연동(T10)까지 검증했습니다.

| 요구사항 분석서의 시험 | 확인한 결과 |
|---|---|
| T01·T04·T05 | 해제 상태·다른 클래스·구역 밖에서는 사건 0건. 동시 검출은 한 번만 누적했고, 짧은 사전 버퍼와 모드 재시작을 확인했습니다. 9,999ms 사건은 필터에서 제외되고 10,000ms 사건은 포함됐습니다. |
| T02 | 실제 YOLOv5 → HTTP 201 → 로그인한 웹 상세에서 같은 사건을 확인했습니다. 감지 8초·영상 20초였고 내려받은 H.264 클립의 80프레임을 모두 디코딩했습니다. |
| T03·T11 | 4.9초 가림은 한 건, 5.0초는 두 건이었습니다. 같은 사람이 화면에 계속 보이는 영상에서도 구역에 들어온 2초만 기록됐습니다. |
| T06·T09 | 응답 유실·DB 등록 실패 후 재시도, 영상 바이트 변경 시 409, 만료 후 늦은 재전송 시 410과 파일 정리를 확인했습니다. |
| T07·T08·T12 | 로컬 서버에서 미인증 미디어 요청 401, 타 계정 요청 404, MP4 구간 요청 206을 확인했습니다. 목록 정렬, 공개 사진 게시·수정, 보호된 개별 사진 조회도 테스트했습니다. |
| T10 | 직접 촬영한 출입 영상 3종(53.9초 출입 4건, 11.2초 구역 밖 통행 0건, 26.7초 약 3.1초 가림 1건·23.13초 클립)을 PythonAnywhere HTTPS 서버(`EVENT_RETENTION_DAYS=30`, Force HTTPS)에 자동 게시(HTTP 201)하고, 웹·Android 앱에서 목록·10초 이상 필터·클립 재생까지 확인했습니다. |

## 보관 및 배포 설정

서버는 등록을 완료한 시각부터 기본 7일 동안 사건을 제공합니다. 만료 시점부터 조회에서 제외되고, `python manage.py purge_expired_events`를 실행하면 만료된 사진·영상·사건 정보를 지웁니다. 배포 시 이 명령을 정기 작업으로 등록합니다. 서버는 삭제된 사건의 소유자·UUID를 기억해 뒤늦은 재전송에 HTTP 410을 반환합니다.

| 설정 | 역할 |
|---|---|
| `DJANGO_DEBUG` | 로컬 개발 시 `1`. 배포 기본값은 `0` |
| `DJANGO_SECRET_KEY` | 배포 시 필요한 고정 비밀 키. 개발 모드에서 생략하면 재시작 시 로그인 세션이 풀릴 수 있음 |
| `DJANGO_ALLOWED_HOSTS` | 서비스가 수락할 호스트 이름을 쉼표로 구분 |
| `DJANGO_PRIVATE_MEDIA_ROOT` | 사건 JPEG·MP4 디렉터리. 기본값은 `Service_System/private_media` |
| `EVENT_RETENTION_DAYS` | 새로 등록하는 사건의 보관 일수. 기본값 7 |
| `PHOTOBLOG_SERVER`, `PHOTOBLOG_USERNAME`, `PHOTOBLOG_PASSWORD` | 엣지가 사용할 서비스 주소, 사건 소유자, 토큰 발급에 필요한 비밀번호 |

PythonAnywhere의 WSGI 진입점은 `mysite.wsgi.application`입니다. 배포 환경에 위 Django 설정을 적용한 후 `migrate`, `collectstatic --noinput`을 실행합니다. 정적 파일 매핑에는 `/static/`과 공개 블로그의 `/media/`만 연결합니다. 방범 미디어는 Django가 각 요청에서 소유권을 확인한 후 직접 제공합니다.

## 기존 코드 출처

공통평가 02의 Django `blog` 앱과 이미지 API, Gradle 프로젝트와 Java 목록·상세 흐름, 엣지의 클래스 출현 감지·전송 대기열을 기반으로 구현했습니다. YOLOv5 v7.0 추론에 사용한 원본과 라이선스는 `Edge_System/third_party/yolov5/`에 있고, 가중치 출처와 해시는 `Edge_System/MODEL.json`에 있습니다. [공통평가 02](https://github.com/AspirantEstelle/photoblog-evaluation02) · [YOLOv5 v7.0](https://github.com/ultralytics/yolov5/tree/v7.0)
