# GitHub Push Automation Script for 쇼츠대본생성 프로젝트
# 사용법: .\github_push.ps1 -RepoUrl "https://github.com/사용자명/레포지토리명.git"

param (
    [string]$RepoUrl
)

# 콘솔 출력 인코딩 UTF-8 설정
$OutputEncoding = [System.Text.Encoding]::UTF8

function Log-Info ($msg) {
    Write-Host "[*] $msg" -ForegroundColor Cyan
}

function Log-Error ($msg) {
    Write-Host "[!] ERROR: $msg" -ForegroundColor Red
}

# 1. RepoUrl 파라미터가 없으면 입력 받음
if (-not $RepoUrl) {
    $RepoUrl = Read-Host "GitHub Repository URL을 입력해 주세요 (예: https://github.com/username/project.git)"
}

if (-not $RepoUrl.StartsWith("http")) {
    Log-Error "올바른 깃허브 주소가 아닙니다."
    exit 1
}

# 2. .gitignore 파일 작성 (불필요한 파일 깃 제외)
$GitignorePath = ".gitignore"
if (-not (Test-Path $GitignorePath)) {
    Log-Info ".gitignore 파일 생성 중..."
    $GitignoreContent = @"
# Python
__pycache__/
*.pyc
*.pyo
*.pyd
.Python
env/
venv/
pip-log.txt
pip-delete-this-directory.txt
.venv/
var/
.env

# Temp/Output
temp_sub_*
temp_aud_*
output/
videos.txt

# OS
.DS_Store
Thumbs.db
"@
    Set-Content -Path $GitignorePath -Value $GitignoreContent -Encoding utf8
}

# 3. Git 초기화 확인
if (-not (Test-Path ".git")) {
    Log-Info "Git 저장소를 초기화합니다..."
    git init
} else {
    Log-Info "이미 초기화된 Git 저장소입니다."
}

# 4. 파일 추가 및 최초 커밋
Log-Info "파일들을 스테이징 영역에 추가합니다..."
git add .

Log-Info "최초 커밋을 진행합니다..."
git commit -m "Initialize project: Added Web GUI, FastAPI Backend, and Firebase configs"

# 5. 브랜치명을 main으로 변경
Log-Info "기본 브랜치 이름을 'main'으로 설정합니다..."
git branch -M main

# 6. 원격 레포지토리 연결 및 푸시
# 기존 원격지(origin)가 있으면 삭제 후 추가
$RemoteCheck = git remote
if ($RemoteCheck -contains "origin") {
    Log-Info "기존 origin 설정을 갱신합니다..."
    git remote remove origin
}

Log-Info "원격 저장소를 연결합니다: $RepoUrl"
git remote add origin $RepoUrl

Log-Info "깃허브로 최초 푸시를 실행합니다 (로그인이 필요할 수 있습니다)..."
git push -u origin main

if ($LASTEXITCODE -eq 0) {
    Log-Info "GitHub 업로드가 성공적으로 완료되었습니다!"
} else {
    Log-Error "GitHub 푸시 중 오류가 발생했습니다. 로그인을 완료하고 직접 'git push -u origin main'을 실행해 보세요."
}
