import os
import sys
import re
import json
import time
import argparse
import requests
from bs4 import BeautifulSoup
import yt_dlp
from openai import OpenAI

# Windows 콘솔 한글 깨짐 방지
sys.stdout.reconfigure(encoding='utf-8')

# 기본 설정값
APIFY_TOKEN = os.environ.get("APIFY_TOKEN", "")
INPOCK_URL = 'https://link.inpock.co.kr/y_s'
OUTPUT_DIR = './output'

def log(msg):
    print(f"[*] {msg}")

def error_log(msg):
    print(f"[!] ERROR: {msg}", file=sys.stderr)

# 1. 인포크링크 상품 파싱
def get_inpock_products():
    log(f"인포크링크({INPOCK_URL})에서 상품 목록을 가져오는 중...")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    try:
        resp = requests.get(INPOCK_URL, headers=headers, timeout=10)
        if resp.status_code != 200:
            error_log(f"인포크링크 로드 실패 (Status Code: {resp.status_code})")
            return {}
        
        soup = BeautifulSoup(resp.text, 'html.parser')
        next_data = soup.find('script', id='__NEXT_DATA__')
        if not next_data:
            error_log("인포크링크 페이지에서 __NEXT_DATA__ 스크립트를 찾을 수 없습니다.")
            return {}
            
        data = json.loads(next_data.string)
        blocks = data.get("props", {}).get("pageProps", {}).get("blocks", [])
        
        products = {}
        for block in blocks:
            if block.get("block_type") == "link":
                title = block.get("title", "").strip()
                url = block.get("url", "")
                full_url = f"https://link.inpock.co.kr{url}" if url.startswith('/') else url
                
                # 제목에서 숫자(상품 번호) 추출 (예: "2530. 묵은때 제거제" -> "2530")
                match = re.match(r'^(\d+)', title)
                if match:
                    product_num = match.group(1)
                    products[product_num] = {
                        "title": title,
                        "url": full_url,
                        "original_title": title
                    }
        
        log(f"인포크링크 파싱 완료: 총 {len(products)}개의 번호 매핑된 상품을 발견했습니다.")
        return products
    except Exception as e:
        error_log(f"인포크링크 파싱 중 오류 발생: {e}")
        return {}

# 2. Apify를 통한 틱톡 비디오 목록 수집
def fetch_tiktok_videos_apify(profile_name='5s_shopping', limit=5):
    log(f"Apify API를 통해 틱톡 프로필 '@{profile_name}'의 최근 영상 {limit}개를 수집합니다...")
    run_url = f"https://api.apify.com/v2/acts/apify~tiktok-scraper/runs?token={APIFY_TOKEN}"
    payload = {
        "profiles": [profile_name],
        "resultsPerPage": limit,
        "shouldDownloadVideos": False,
        "shouldDownloadCovers": False,
        "shouldDownloadSlideshowImages": False
    }
    
    try:
        # 1) Scraper Run 실행 트리거
        resp = requests.post(run_url, json=payload, timeout=15)
        if resp.status_code not in [200, 201]:
            error_log(f"Apify Scraper 실행 실패 (Status: {resp.status_code})")
            return []
            
        run_data = resp.json()
        run_id = run_data.get("data", {}).get("id")
        dataset_id = run_data.get("data", {}).get("defaultDatasetId")
        log(f"Apify 작업 시작됨 (Run ID: {run_id}, Dataset ID: {dataset_id})")
        
        # 2) 작업 완료 폴링 (최대 120초 대기)
        status_url = f"https://api.apify.com/v2/actor-runs/{run_id}?token={APIFY_TOKEN}"
        for attempt in range(24):
            time.sleep(5)
            status_resp = requests.get(status_url, timeout=10)
            if status_resp.status_code == 200:
                status_data = status_resp.json()
                status = status_data.get("data", {}).get("status")
                log(f"Apify 작업 상태 확인 중... 현재 상태: {status}")
                if status == "SUCCEEDED":
                    break
                elif status in ["FAILED", "ABORTED", "TIMED-OUT"]:
                    error_log(f"Apify 작업이 비정상 종료되었습니다: {status}")
                    return []
        
        # 3) 데이터셋 결과 가져오기
        items_url = f"https://api.apify.com/v2/datasets/{dataset_id}/items?token={APIFY_TOKEN}"
        items_resp = requests.get(items_url, timeout=15)
        if items_resp.status_code == 200:
            videos = items_resp.json()
            log(f"Apify로부터 {len(videos)}개의 비디오 정보를 가져왔습니다.")
            
            result = []
            for item in videos:
                video_url = item.get("webVideoUrl") or item.get("share_url")
                # Apify는 간혹 share_url만 줄 때가 있으므로 포맷 정비
                if video_url:
                    result.append({
                        "id": item.get("id"),
                        "url": video_url,
                        "caption": item.get("title") or item.get("desc") or ""
                    })
            return result
        else:
            error_log(f"데이터셋 다운로드 실패 (Status: {items_resp.status_code})")
            return []
            
    except Exception as e:
        error_log(f"Apify를 통한 틱톡 수집 중 오류 발생: {e}")
        return []

# 3. VTT 자막 파일 대본 정제 유틸리티
def clean_vtt_subtitle(vtt_file_path):
    if not os.path.exists(vtt_file_path):
        return ""
        
    try:
        with open(vtt_file_path, 'r', encoding='utf-8') as f:
            content = f.read()
            
        lines = content.split('\n')
        cleaned_lines = []
        
        for line in lines:
            line = line.strip()
            # 헤더 정보 패스
            if not line or line == 'WEBVTT' or line.startswith('Kind:') or line.startswith('Language:'):
                continue
            # 타임코드 줄 패스 (00:00:00.000 --> 00:00:03.000)
            if '-->' in line:
                continue
            
            # HTML 태그 제거 (<c> 등)
            line = re.sub(r'<[^>]+>', '', line)
            
            # 이전 행과 중복되는 텍스트는 패스 (VTT 자동 자막 특성 보완)
            if cleaned_lines and cleaned_lines[-1] == line:
                continue
                
            cleaned_lines.append(line)
            
        return " ".join(cleaned_lines)
    except Exception as e:
        error_log(f"자막 정제 중 오류 발생 ({vtt_file_path}): {e}")
        return ""

# 4. 개별 비디오 자막 추출 (yt-dlp 및 Whisper API 지원)
def extract_video_script(video_url, openai_client=None):
    log(f"자막 추출 시도: {video_url}")
    
    # 1) yt-dlp로 내장 자동 자막(VTT) 추출 시도
    temp_prefix = f"temp_sub_{int(time.time())}"
    ydl_opts_sub = {
        'writeautosub': True,
        'subtitleslangs': ['ko'],
        'skip_download': True,
        'outtmpl': temp_prefix,
        'quiet': True,
        'no_warnings': True
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts_sub) as ydl:
            ydl.download([video_url])
            
        # 생성된 자막 파일 검색 (.vtt)
        vtt_file = None
        for f in os.listdir('.'):
            if f.startswith(temp_prefix) and f.endswith('.vtt'):
                vtt_file = f
                break
                
        if vtt_file:
            log("틱톡 내장 자동 생성 자막을 찾았습니다. 자막 파일 파싱을 수행합니다.")
            script_text = clean_vtt_subtitle(vtt_file)
            try:
                os.remove(vtt_file)
            except:
                pass
            if script_text.strip():
                return script_text, "Tiktok Auto Subtitles"
    except Exception as e:
        log(f"내장 자막 다운로드 시도 실패 (Whisper STT 대안 실행 예정): {e}")

    # 2) 내장 자막이 없거나 파싱에 실패한 경우 -> 오디오 다운로드 후 Whisper STT 실행
    if not openai_client:
        log("OpenAI API 키가 제공되지 않아 음성인식(STT) 자막 추출을 진행할 수 없습니다.")
        return "", "No Subtitles (OpenAI API Key Missing)"

    log("틱톡 내장 자막이 없어 오디오 추출 후 OpenAI Whisper STT 음성인식을 시작합니다...")
    temp_audio_template = f"temp_aud_{int(time.time())}"
    ydl_opts_audio = {
        'format': 'ba[ext=m4a]/ba/bestaudio', # 가벼운 오디오 포맷 우선 다운로드하여 속도 대폭 향상
        'skip_download': False,
        'outtmpl': temp_audio_template,
        'quiet': True,
        'no_warnings': True
    }
    
    audio_file = None
    try:
        with yt_dlp.YoutubeDL(ydl_opts_audio) as ydl:
            ydl.download([video_url])
            
        # 오디오 실제 파일명 매칭 (확장자 m4a 등)
        original_audio_file = None
        for f in os.listdir('.'):
            if f.startswith(temp_audio_template):
                original_audio_file = f
                break
                
        if not original_audio_file or not os.path.exists(original_audio_file):
            raise FileNotFoundError("오디오 다운로드 파일 유실")
            
        # OpenAI Whisper API가 인식할 수 있는 확장자가 없으면 강제로 .m4a를 붙여 파일명 변경(Rename)
        supported_exts = ['.flac', '.m4a', '.mp3', '.mp4', '.mpeg', '.mpga', '.oga', '.ogg', '.wav', '.webm']
        _, file_ext = os.path.splitext(original_audio_file)
        
        if file_ext.lower() not in supported_exts:
            audio_file = original_audio_file + ".m4a"
            os.rename(original_audio_file, audio_file)
            log(f"오디오 파일명 강제 조정: {original_audio_file} -> {audio_file}")
        else:
            audio_file = original_audio_file
            
        # Whisper API 호출
        log("오디오 파일 다운로드 완료. Whisper API에 음성 텍스트 변환 요청 중...")
        with open(audio_file, "rb") as audio:
            transcript = openai_client.audio.transcriptions.create(
                model="whisper-1",
                file=audio,
                language="ko",
                temperature=0.0, # 이상 텍스트 반복 방지 및 높은 일관성 확보
                prompt="이 영상은 틱톡 쇼핑 쇼츠 채널의 상품 소개 리뷰 대본입니다. 꿀템, 추천템, 제품 번호 등이 자연스럽게 나오도록 한글 받아쓰기를 완료해 주세요." # 한글 정확도 향상용 콘텍스트
            )
        script_text = transcript.text
        
        # 파일 정리
        try:
            os.remove(audio_file)
        except:
            pass
            
        log("Whisper STT 자막 변환 성공!")
        return script_text, "OpenAI Whisper STT"
    except Exception as e:
        error_log(f"Whisper STT 처리 실패: {e}")
        if audio_file and os.path.exists(audio_file):
            try:
                os.remove(audio_file)
            except:
                pass
        return "", f"STT Failed: {str(e)}"

# 5. 비디오 및 상품 매칭 및 결과 저장
def process_and_save(video, products, openai_client):
    video_url = video["url"]
    caption = video["caption"]
    
    # 1) 자막 추출
    script_text, source_type = extract_video_script(video_url, openai_client)
    
    # 2) 매칭 키워드(상품 번호) 탐색
    # 비디오 캡션과 자막 텍스트에서 숫자를 탐색합니다.
    # 예: #2530, 2530번, [2530] 혹은 단순 4자리 숫자 등
    matched_num = None
    
    # 정규식 패턴 후보들
    patterns = [
        r'#(\d+)',            # #2530
        r'(\d+)번',           # 2530번
        r'No\.?\s*(\d+)',      # No.2530, No 2530
        r'\b(\d{4})\b'         # 독립된 4자리 숫자
    ]
    
    # 캡션에서 먼저 검색
    for pattern in patterns:
        matches = re.findall(pattern, caption, re.IGNORECASE)
        if matches:
            for num in matches:
                if num in products:
                    matched_num = num
                    break
        if matched_num:
            break
            
    # 매칭 실패 시 자막 텍스트에서도 검색
    if not matched_num and script_text:
        for pattern in patterns:
            matches = re.findall(pattern, script_text, re.IGNORECASE)
            if matches:
                for num in matches:
                    if num in products:
                        matched_num = num
                        break
            if matched_num:
                break
                
    # 3) 파일명 및 경로 설정
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if matched_num:
        product_info = products[matched_num]
        safe_title = re.sub(r'[\\/*?:"<>|]', "", product_info['title'])
        filename = f"{matched_num}_{safe_title}.txt"
        log(f"==> 매칭 완료! 상품 번호: {matched_num} -> 파일명: {filename}")
    else:
        # 매칭 실패 시 비디오 ID 사용
        video_id = video.get("id") or "unknown_" + str(int(time.time()))
        filename = f"unmatched_{video_id}.txt"
        log(f"==> [경고] 상품 매칭 실패. 파일명: {filename}")
        
    filepath = os.path.join(OUTPUT_DIR, filename)
    
    # 4) TXT 내용 작성 및 저장
    try:
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write("==================================================\n")
            if matched_num:
                f.write(f"상품명     : {products[matched_num]['original_title']}\n")
                f.write(f"구매처 링크 : {products[matched_num]['url']}\n")
            else:
                f.write("상품명     : [매칭 실패]\n")
                f.write("구매처 링크 : [인포크링크에서 상품 번호를 찾지 못함]\n")
            f.write(f"틱톡 링크   : {video_url}\n")
            f.write(f"틱톡 캡션   : {caption.strip()}\n")
            f.write(f"자막 출처   : {source_type}\n")
            f.write("==================================================\n\n")
            f.write("[영상 자막 대본]\n")
            if script_text.strip():
                f.write(script_text)
            else:
                f.write("(추출된 자막 텍스트가 없습니다. 오디오 음성이 없거나 API 에러일 수 있습니다.)")
            f.write("\n")
        log(f"파일 저장 완료: {filepath}")
    except Exception as e:
        error_log(f"파일 쓰기 실패 ({filepath}): {e}")

# 메인 실행 흐름
def main():
    parser = argparse.ArgumentParser(description="Tiktok 쇼핑 쇼츠 자막 분리 추출기")
    parser.add_argument("--url", default="https://www.tiktok.com/@5s_shopping", help="틱톡 프로필 링크")
    parser.add_argument("--limit", type=int, default=5, help="추출할 동영상 개수")
    parser.add_argument("--openai-key", default=None, help="OpenAI API Key (Whisper STT용)")
    parser.add_argument("--input-file", default=None, help="수동 비디오 URL 입력 텍스트 파일 경로 (줄바꿈 구분)")
    parser.add_argument("--apify-token", default=None, help="Apify API Token")
    
    args = parser.parse_args()
    
    # Apify 토큰 동적 업데이트
    global APIFY_TOKEN
    if args.apify_token:
        APIFY_TOKEN = args.apify_token
    
    # 1. 인포크링크 상품 DB 생성
    products = get_inpock_products()
    if not products:
        log("인포크링크 상품 정보를 불러오지 못했습니다. 매칭 없이 비디오별 자막만 추출합니다.")
        
    # 2. OpenAI 클라이언트 세팅
    openai_key = args.openai_key or os.environ.get("OPENAI_API_KEY")
    openai_client = None
    if openai_key:
        log("OpenAI API 키를 불러왔습니다. Whisper STT가 활성화됩니다.")
        openai_client = OpenAI(api_key=openai_key)
    else:
        log("[경고] OpenAI API Key가 설정되지 않았습니다. 자막 내장 영상 위주로 추출하며, 음성 전용 영상은 자막 추출이 제한됩니다.")
        
    # 3. 수집할 비디오 목록 확보
    videos = []
    
    # 수동 파일 입력 우선
    if args.input_file:
        if os.path.exists(args.input_file):
            log(f"입력 파일 '{args.input_file}'로부터 비디오 링크를 읽어옵니다...")
            with open(args.input_file, 'r', encoding='utf-8') as f:
                urls = [line.strip() for line in f if line.strip() and line.strip().startswith('http')]
            for idx, u in enumerate(urls[:args.limit]):
                videos.append({
                    "id": f"manual_{idx}",
                    "url": u,
                    "caption": ""
                })
        else:
            error_log(f"입력 파일 '{args.input_file}'을 찾을 수 없습니다.")
            sys.exit(1)
    else:
        # Apify를 통한 틱톡 프로필 크롤링
        profile_match = re.search(r'@([a-zA-Z0-9_\.]+)', args.url)
        profile_name = profile_match.group(1) if profile_match else '5s_shopping'
        
        videos = fetch_tiktok_videos_apify(profile_name, args.limit)
        
        # 만약 Apify 수집이 실패한 경우 로컬 fallback 시도
        if not videos:
            log("Apify 수집 결과가 없습니다. yt-dlp 로컬 프로필 수집을 백업으로 시도합니다...")
            try:
                ydl_opts = {
                    'extract_flat': True,
                    'skip_download': True,
                    'quiet': True,
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(args.url, download=False)
                    entries = info.get('entries', [])
                    log(f"yt-dlp 프로필 수집 성공: 총 {len(entries)}개의 비디오 획득")
                    for entry in entries[:args.limit]:
                        videos.append({
                            "id": entry.get("id"),
                            "url": entry.get("url") or f"https://www.tiktok.com/@{profile_name}/video/{entry.get('id')}",
                            "caption": entry.get("title") or ""
                        })
            except Exception as e:
                error_log(f"yt-dlp 로컬 수집 백업 실패: {e}")
                
    if not videos:
        error_log("추출할 비디오 목록을 가져오지 못했습니다. 프로그램을 종료합니다.")
        sys.exit(1)
        
    log(f"총 {len(videos)}개의 비디오 처리를 시작합니다...")
    
    # 4. 각 비디오별 자막 추출 및 저장 루프 실행
    for idx, video in enumerate(videos):
        log(f"\n[{idx+1}/{len(videos)}] 비디오 처리 중: {video['url']}")
        process_and_save(video, products, openai_client)
        
    log("\n[★] 모든 작업이 완료되었습니다! './output' 디렉토리에서 분리된 자막 파일을 확인하세요.")

if __name__ == "__main__":
    main()
