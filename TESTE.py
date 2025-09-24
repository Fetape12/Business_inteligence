import time
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from webdriver_manager.chrome import ChromeDriverManager

# === CONFIGURAÇÕES ===
EMAIL = "felipetartaro@usp.br"
SENHA = "Fe14032001@"
CHROME_PATH = "C:/Program Files/Google/Chrome/Application/chrome.exe"
TEST_PROFILE_URL = "https://www.linkedin.com/in/rogerio-alves-43b39574"

# === CONFIGURAR O NAVEGADOR ===
def configurar_driver():
    print("🔧 Inicializando o ChromeDriver...")
    options = Options()
    options.binary_location = CHROME_PATH
    options.add_argument("--window-size=1920,1080")
    # NÃO usar headless para ver o processo
    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)
    print("✅ ChromeDriver pronto.")
    return driver

# === LOGIN COM E-MAIL E SENHA ===
def login_com_email_senha(driver, email, senha):
    print("🔐 Acessando a página de login do LinkedIn...")
    driver.get("https://www.linkedin.com/login")
    time.sleep(2)

    print("🧾 Preenchendo dados de login...")
    driver.find_element(By.ID, "username").send_keys(email)
    driver.find_element(By.ID, "password").send_keys(senha)
    driver.find_element(By.XPATH, "//button[@type='submit']").click()
    time.sleep(5)

    if "feed" in driver.current_url or "checkpoint" in driver.current_url:
        print("✅ Login realizado com sucesso!")
    else:
        print("⚠️ Login pode ter falhado. Verifique se há captcha ou autenticação em duas etapas.")

# === EXTRAÇÃO DE UM PERFIL ===
def extrair_dados_perfil(driver, url):
    print(f"\n➡️ Acessando perfil: {url}")
    driver.get(url)
    time.sleep(4)

    info = {
        "Nome": None,
        "Título": None,
        "Experiência": None,
        "Formação": None,
        "Competências": None
    }

    try:
        info["Nome"] = driver.find_element(By.CSS_SELECTOR, "h1.text-heading-xlarge").text
        print(f"🔹 Nome: {info['Nome']}")
    except:
        print("❌ Nome não encontrado")

    try:
        info["Título"] = driver.find_element(By.CSS_SELECTOR, "div.text-body-medium.break-words").text
        print(f"🔹 Título: {info['Título']}")
    except:
        print("❌ Título não encontrado")

    try:
        page = driver.page_source
        if "Experiência" in page:
            experiencia = page.split("Experiência")[1].split("Formação acadêmica")[0][:500]
            info["Experiência"] = experiencia
            print("🔹 Experiência encontrada")
        if "Formação acadêmica" in page:
            formacao = page.split("Formação acadêmica")[1].split("Licenças")[0][:300]
            info["Formação"] = formacao
            print("🔹 Formação acadêmica encontrada")
        if "Competências" in page:
            competencias = page.split("Competências")[1].split("Recomendações")[0][:300]
            info["Competências"] = competencias
            print("🔹 Competências encontradas")
    except:
        print("⚠️ Não foi possível processar conteúdo da página.")

    print("\n📝 RESUMO DOS DADOS EXTRAÍDOS:")
    for k, v in info.items():
        print(f"{k}: {v if v else 'N/D'}")

# === EXECUÇÃO DO TESTE ===
if __name__ == "__main__":
    print("🚀 Iniciando script de teste para perfil do LinkedIn...")
    driver = configurar_driver()
    login_com_email_senha(driver, EMAIL, SENHA)
    extrair_dados_perfil(driver, TEST_PROFILE_URL)
    driver.quit()
    print("✅ Execução finalizada.")
