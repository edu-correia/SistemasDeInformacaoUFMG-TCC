import os
import re
from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns
from scipy import stats

# =====================================================================
# CONFIGURAÇÕES VISUAIS DE ALTA RESOLUÇÃO (PÔSTER A2)
# =====================================================================
OUTPUT_DIR = Path("./graficos_resultados")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

plt.rcParams['font.sans-serif'] = 'DejaVu Sans'
plt.rcParams['axes.edgecolor'] = '#333333'
plt.rcParams['axes.linewidth'] = 0.8
plt.rcParams['figure.dpi'] = 300
plt.rcParams['savefig.dpi'] = 300
sns.set_theme(style="whitegrid", font="sans-serif")

MODEL_COLORS = {
    "AI_light": "#1E88E5",     # Azul Royal
    "AI_medium": "#FB8C00",    # Laranja Vibrante
    "AI_advanced": "#8E24AA"   # Roxo
}

MODEL_MARKERS = {
    "AI_light": "o",
    "AI_medium": "^",
    "AI_advanced": "s"
}

MODEL_LABELS = {
    "AI_light": "AI Light",
    "AI_medium": "AI Medium",
    "AI_advanced": "AI Advanced (Thinking)"
}

DATASET_ROOT_DIRS = [
    Path("./conflicts"),
    Path("./dataset"),
    Path("./dataset2"),
    Path(".")
]

# =====================================================================
# 1. NORMALIZAÇÃO ROBUSTA DE CAMINHOS (TYPE 1 E TYPE 2)
# =====================================================================
def normalize_resolver(name: str) -> str:
    if not isinstance(name, str): return ""
    name_clean = name.strip()
    if "light" in name_clean.lower(): return "AI_light"
    if "medium" in name_clean.lower(): return "AI_medium"
    if "advanced" in name_clean.lower(): return "AI_advanced"
    if "human" in name_clean.lower(): return "Human_M"
    return name_clean

def normalize_scenario_id(scen: str) -> str:
    if not isinstance(scen, str): return ""
    s = scen.strip().replace("\\", "/").rstrip("/")
    s = re.sub(r"^\.?/(?:dataset\w*|conflicts\w*)/", "", s)
    s = re.sub(r"^(?:dataset\w*|conflicts\w*)/", "", s)
    s = re.sub(r"^dataset_.*?/", "", s)
    return s

def find_scenario_folder(scenario_id: str) -> Path | None:
    """Localiza a pasta física de um cenário em qualquer um dos diretórios de dados."""
    clean_id = normalize_scenario_id(scenario_id)

    for root_dir in DATASET_ROOT_DIRS:
        if not root_dir.exists(): continue
        cand = root_dir / clean_id
        if cand.is_dir(): return cand

        leaf = Path(clean_id).name
        for p in root_dir.glob(f"**/{leaf}"):
            if p.is_dir(): return p

    return None

def compute_strategy_on_the_fly(scenario_id: str, resolver: str) -> str | None:
    """Calcula a estratégia (Select-A, Select-B, Concat, Adapted) diretamente dos arquivos."""
    scen_dir = find_scenario_folder(scenario_id)
    if not scen_dir: return None

    files = os.listdir(scen_dir)
    base_file = next((f for f in files if f.startswith("A.") or f.startswith("O.")), None)
    ext = Path(base_file).suffix if base_file else ""

    a_file = scen_dir / f"A{ext}"
    b_file = scen_dir / f"B{ext}"
    if not (a_file.exists() and b_file.exists()):
        return None

    res_clean = resolver.lower()
    if "light" in res_clean: target_name = f"AI_M_light{ext}"
    elif "medium" in res_clean: target_name = f"AI_M_medium{ext}"
    elif "advanced" in res_clean: target_name = f"AI_M_advanced{ext}"
    elif "human" in res_clean: target_name = f"M{ext}"
    else: return None

    t_file = scen_dir / target_name
    if not t_file.exists():
        t_file = scen_dir / target_name.replace(ext, "")
        if not t_file.exists():
            return None

    try:
        a_lines = set(line.strip() for line in a_file.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip())
        b_lines = set(line.strip() for line in b_file.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip())
        t_lines = [line.strip() for line in t_file.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip()]

        total = len(t_lines)
        if total == 0: return "Select-A"

        ca = sum(1 for L in t_lines if L in a_lines)
        cb = sum(1 for L in t_lines if L in b_lines)
        cnew = sum(1 for L in t_lines if L not in a_lines and L not in b_lines)

        pa = ca / total
        pb = cb / total
        pn = cnew / total

        if pn > 0.20: return "Adapted"
        elif pa > 0.85: return "Select-A"
        elif pb > 0.85: return "Select-B"
        else: return "Concat"
    except Exception:
        return None

# Alias de segurança
compute_strategy_from_files = compute_strategy_on_the_fly

# =====================================================================
# 2. CARREGAMENTO E UNIFICAÇÃO TOTAL DOS DADOS
# =====================================================================
def load_data():
    eval_candidates = [
        Path("./resolutions_evaluation.csv"),
        Path("./resolutions_evaluation-ds2.csv")
    ]
    df_eval_list = [pd.read_csv(f) for f in eval_candidates if f.exists()]
    df_eval = pd.concat(df_eval_list, ignore_index=True) if df_eval_list else pd.DataFrame()

    file_close = Path("./ai_human_closeness_evaluation.csv")
    df_close = pd.read_csv(file_close) if file_close.exists() else pd.DataFrame()

    file_meta = Path("./scenarios_metadata.csv")
    df_meta = pd.read_csv(file_meta) if file_meta.exists() else pd.DataFrame()

    for df in [df_eval, df_close, df_meta]:
        if not df.empty:
            if 'resolver_type' in df.columns:
                df['resolver_type'] = df['resolver_type'].apply(normalize_resolver)
            if 'scenario_id' in df.columns:
                df['scenario_id_norm'] = df['scenario_id'].apply(normalize_scenario_id)

    # 1. Base Qualitativa Unificada (Preserva a totalidade de ai_human_closeness_evaluation.csv)
    if not df_close.empty:
        df_qual = df_close[df_close['resolver_type'].isin(['AI_light', 'AI_medium', 'AI_advanced'])].copy()
    else:
        df_qual = df_eval[df_eval['resolver_type'].isin(['AI_light', 'AI_medium', 'AI_advanced'])].copy()

    # Mescla colunas arquiteturais de df_eval se disponíveis
    if not df_eval.empty and not df_qual.empty:
        arch_cols = [c for c in ['scenario_id_norm', 'resolver_type', 'arch_coh', 'arch_coupl', 'layer_adh', 'conf_layer', 'res_strategy'] if c in df_eval.columns]
        if len(arch_cols) > 2:
            eval_unique = df_eval[arch_cols].drop_duplicates(['scenario_id_norm', 'resolver_type'])
            df_qual = pd.merge(df_qual, eval_unique, on=['scenario_id_norm', 'resolver_type'], how='left')

    # Auto-preenche estratégias ausentes lendo diretamente dos arquivos para garantir 100% de cobertura
    if 'res_strategy' not in df_qual.columns:
        df_qual['res_strategy'] = np.nan

    missing_strat = df_qual[df_qual['res_strategy'].isna()]
    if len(missing_strat) > 0:
        print(f"[ESTRATÉGIA] Calculando estratégias diretamente dos arquivos para {len(missing_strat)} resoluções...")
        for idx in missing_strat.index:
            scen_id = df_qual.at[idx, 'scenario_id']
            res_type = df_qual.at[idx, 'resolver_type']
            calc_strat = compute_strategy_on_the_fly(scen_id, res_type)
            if calc_strat:
                df_qual.at[idx, 'res_strategy'] = calc_strat

    # 2. Base Quantitativa (Testes controlados pelo baseline humano)
    valid_human_scenarios = set()
    if not df_eval.empty:
        human_runs = df_eval[df_eval['resolver_type'] == 'Human_M']
        valid_human_scenarios = set(human_runs[human_runs['tests_total'] > 0]['scenario_id_norm'])

    df_quant = pd.DataFrame()
    if not df_eval.empty:
        df_quant = df_eval[
            (df_eval['scenario_id_norm'].isin(valid_human_scenarios)) &
            (df_eval['resolver_type'].isin(['AI_light', 'AI_medium', 'AI_advanced'])) &
            ((df_eval['tests_total'] > 0) | (df_eval['failure_mode'] == 2))
        ].copy()

    if not df_quant.empty and not df_qual.empty:
        cols_qual = ['scenario_id_norm', 'resolver_type', 'llm_semantic_score', 'overall_closeness']
        cols_to_add = [c for c in cols_qual if c in df_qual.columns and c not in df_quant.columns]
        if cols_to_add:
            df_quant = pd.merge(df_quant, df_qual[['scenario_id_norm', 'resolver_type'] + cols_to_add], on=['scenario_id_norm', 'resolver_type'], how='left')

    return df_meta, df_eval, df_close, df_quant, df_qual

# =====================================================================
# 3. GERAÇÃO DOS GRÁFICOS (SEM N=X E COM MÉDIAS CONSOLIDADAS)
# =====================================================================

def plot_quadrant_summary(df_quant: pd.DataFrame):
    """Slide 1: Julgamento da IA vs Realidade dos Testes (Médias por Modelo)."""
    plt.figure(figsize=(8.5, 6.8))

    score_col = 'llm_semantic_score' if 'llm_semantic_score' in df_quant.columns else 'llm_score'
    data = df_quant[df_quant[score_col].notna()].copy()

    for model in ['AI_light', 'AI_medium', 'AI_advanced']:
        sub = data[data['resolver_type'] == model]
        if sub.empty: continue

        x_mean = sub[score_col].mean()
        x_std = sub[score_col].std()
        y_mean = (sub['test_pass_rate'].fillna(0.0) * 100).mean()
        y_std = (sub['test_pass_rate'].fillna(0.0) * 100).std()

        plt.errorbar(
            x_mean, y_mean,
            xerr=x_std if pd.notna(x_std) else 0,
            yerr=y_std if pd.notna(y_std) else 0,
            fmt=MODEL_MARKERS[model],
            color=MODEL_COLORS[model],
            ecolor=MODEL_COLORS[model],
            elinewidth=2,
            capsize=6,
            capthick=1.5,
            markersize=14,
            label=f"{MODEL_LABELS[model]} (Média ± DP)",
            markeredgecolor='black',
            markeredgewidth=1.2,
            alpha=0.95
        )

        offset_y = 4 if model != 'AI_medium' else -6
        plt.annotate(
            f"{MODEL_LABELS[model]}\n({x_mean:.2f}, {y_mean:.1f}%)",
            (x_mean, y_mean),
            textcoords="offset points",
            xytext=(15, offset_y),
            fontsize=9.5,
            fontweight='bold',
            color=MODEL_COLORS[model],
            bbox=dict(boxstyle='round,pad=0.25', facecolor='white', alpha=0.8, edgecolor='#cccccc')
        )

    plt.axvline(0.5, color='#777777', linestyle='--', linewidth=1.2)
    plt.axhline(50, color='#777777', linestyle='--', linewidth=1.2)

    bbox_props = dict(boxstyle='round,pad=0.35', facecolor='white', alpha=0.9, edgecolor='#bbbbbb')
    plt.text(0.03, 93, "Falso Negativo da IA\n(Testes passaram, IA achou fraco)", fontsize=8, color='#444444', bbox=bbox_props)
    plt.text(0.55, 93, "CONSENSO POSITIVO\n(IA aprovou e testes passaram)", fontsize=8, fontweight='bold', color='#1b5e20', bbox=bbox_props)
    plt.text(0.03, 7, "CONSENSO NEGATIVO\n(IA reprovou e testes falharam)", fontsize=8, fontweight='bold', color='#b71c1c', bbox=bbox_props)
    plt.text(0.55, 7, "ALUCINAÇÃO ELEGANTE\n(IA aprovou, testes reprovaram)", fontsize=8, fontweight='bold', color='#e65100', bbox=bbox_props)

    plt.title("Síntese: Julgamento Semântico da IA vs. Taxa Real de Testes", fontsize=12, fontweight='bold', pad=15)
    plt.xlabel("Nota Semântica Média da IA (LLM-as-a-Judge) [0.0 - 1.0]", fontsize=10.5, labelpad=8)
    plt.ylabel("Taxa Média de Aprovação nos Testes Unitários (%)", fontsize=10.5, labelpad=8)
    plt.xlim(-0.03, 1.03)
    plt.ylim(-3, 103)
    plt.legend(frameon=True, facecolor='white', loc='lower right', fontsize=8.5)
    plt.tight_layout()

    out_file = OUTPUT_DIR / "1_dispersao_4_quadrantes.png"
    plt.savefig(out_file)
    plt.close()
    print(f"  [OK] Gráfico 1 salvo: {out_file.name}")

def plot_stacked_failure_modes(df_quant: pd.DataFrame):
    """Slide 2: Barras 100% Empilhadas por Modo de Falha."""
    plt.figure(figsize=(10, 4.6))
    models = ['AI_light', 'AI_medium', 'AI_advanced']
    data = []

    for model in models:
        sub = df_quant[df_quant['resolver_type'] == model]
        total = len(sub)
        label_clean = MODEL_LABELS[model]

        if total == 0:
            data.append({"Model": label_clean, "Sucesso": 0, "Falha de Lógica": 0, "Erro de Build": 0, "Timeout": 0})
            continue

        m0 = (sub['failure_mode'] == 0).sum() / total * 100
        m3 = (sub['failure_mode'] == 3).sum() / total * 100
        m2 = (sub['failure_mode'] == 2).sum() / total * 100
        m4 = (sub['failure_mode'] == 4).sum() / total * 100

        data.append({
            "Model": label_clean,
            "Sucesso": m0,
            "Falha de Lógica": m3,
            "Erro de Build": m2,
            "Timeout": m4
        })

    df_bar = pd.DataFrame(data).set_index("Model")
    colors = ['#2E7D32', '#F57C00', '#D32F2F', '#7B1FA2']
    labels = ['Sucesso Pleno (100% Testes)', 'Falha de Asserção (Lógica)', 'Erro de Compilação/Build', 'Timeout']

    ax = df_bar.plot(kind='barh', stacked=True, color=colors, figsize=(10, 4.5), edgecolor='white', width=0.55)

    for p in ax.patches:
        w = p.get_width()
        if w >= 5.0:
            ax.annotate(f"{w:.1f}%", (p.get_x() + w / 2, p.get_y() + p.get_height() / 2),
                        ha='center', va='center', color='white', fontweight='bold', fontsize=8.5)

    plt.title("Modos de Falha na Execução dos Testes Automatizados", fontsize=11.5, fontweight='bold', pad=15)
    plt.xlabel("Porcentagem dos Conflitos Avaliados (%)", fontsize=10, labelpad=8)
    plt.ylabel("")
    plt.xlim(0, 100)
    plt.legend(labels, bbox_to_anchor=(0.5, -0.22), loc='upper center', ncol=4, frameon=False, fontsize=8.5)
    plt.tight_layout()

    out_file = OUTPUT_DIR / "2_barras_modos_falha_QT1.png"
    plt.savefig(out_file)
    plt.close()
    print(f"  [OK] Gráfico 2 salvo: {out_file.name}")

def plot_radar_criteria(df_qual: pd.DataFrame):
    """
    Substituto do Radar: Gráfico de Barras Agrupadas das 5 Dimensões de Fidelidade.
    Eixo Y ajustado de 0.60 a 1.00 para acomodar a variação da Sintaxe AST.
    """
    categories = ['Zona de Conflito', 'Tokens (Léxico)', 'Sintaxe AST', 'Texto Global', 'Semântica LLM']
    models = ['AI_light', 'AI_medium', 'AI_advanced']

    # Coleta as médias reais
    data = []
    for model in models:
        sub = df_qual[df_qual['resolver_type'] == model]
        if sub.empty:
            continue
        v_conf = sub['conflict_zone_sim'].dropna().mean() if 'conflict_zone_sim' in sub else 0.0
        v_tok = sub['token_sim'].dropna().mean() if 'token_sim' in sub else 0.0
        v_ast = sub['ast_sim'].dropna().mean() if 'ast_sim' in sub else 0.0
        v_txt = sub['text_sim'].dropna().mean() if 'text_sim' in sub else 0.0
        v_llm = sub['llm_semantic_score'].dropna().mean() if 'llm_semantic_score' in sub else 0.0

        data.append({
            "model_key": model,
            "model_name": MODEL_LABELS[model],
            "values": [v_conf, v_tok, v_ast, v_txt, v_llm]
        })

    fig, ax = plt.subplots(figsize=(10.5, 5.5))

    x = np.arange(len(categories))
    width = 0.25  # Largura das barras

    # Plota as barras agrupadas
    for idx, item in enumerate(data):
        offset = (idx - 1) * width
        m_key = item["model_key"]
        vals = item["values"]
        rects = ax.bar(
            x + offset, vals, width,
            label=item["model_name"],
            color=MODEL_COLORS[m_key],
            edgecolor='black',
            linewidth=0.7,
            alpha=0.9
        )

        # Anota o valor exato no topo de cada barra
        for rect in rects:
            h = rect.get_height()
            ax.annotate(
                f'{h:.3f}',
                xy=(rect.get_x() + rect.get_width() / 2, h),
                xytext=(0, 3),
                textcoords="offset points",
                ha='center', va='bottom',
                fontsize=8.5,
                fontweight='bold',
                rotation=0
            )

    # Configuração dos Eixos com Zoom ampliado (0.60 a 1.00)
    ax.set_ylabel("Índice Médio de Similaridade [0.0 - 1.0]", fontsize=11, labelpad=8)
    ax.set_title("Comparativo das 5 Dimensões Reais de Fidelidade por Modelo de IA", fontsize=12.5, fontweight='bold', pad=18)
    ax.set_xticks(x)
    ax.set_xticklabels(categories, fontsize=10, fontweight='bold')
    
    # Escala de 0.60 a 1.03 para não cortar o topo dos números
    ax.set_ylim(0.60, 1.03)
    ax.set_yticks([0.60, 0.70, 0.80, 0.90, 1.00])
    ax.set_yticklabels(["0.60", "0.70", "0.80", "0.90", "1.00"], fontsize=9)

    ax.legend(frameon=True, facecolor='white', loc='lower right', fontsize=9.5)
    plt.tight_layout()

    out_file = OUTPUT_DIR / "3_radar_criterios_subjetivos_QL2.png"
    plt.savefig(out_file)
    plt.close()
    print(f"  [OK] Gráfico 3 salvo (Barras Agrupadas com Zoom 0.60 - 1.00): {out_file.name}")

def plot_regression_architecture_similarity(df_qual: pd.DataFrame, df_meta: pd.DataFrame):
    """Slide 4: Qualidade Arquitetural vs. Fidelidade Global (Médias por Modelo)."""
    plt.figure(figsize=(8.8, 6.5))
    data = df_qual.copy()

    if 'arch_coh' in data.columns and 'layer_adh' in data.columns and data['arch_coh'].notna().sum() > 10:
        if 'arch_coupl' in data.columns:
            data['arch_quality'] = (data['arch_coh'] + (6 - data['arch_coupl']) + data['layer_adh']) / 3.0
        else:
            data['arch_quality'] = (data['arch_coh'] + data['layer_adh']) / 2.0
        x_col = 'arch_quality'
        x_label = "Qualidade Arquitetural Média (Coesão, Desacoplamento e Camadas) [1.0 - 5.0]"
    elif not df_meta.empty and 'fan_out' in df_meta.columns:
        data = pd.merge(data, df_meta[['scenario_id_norm', 'fan_out']].drop_duplicates('scenario_id_norm'), on='scenario_id_norm', how='left')
        x_col = 'fan_out'
        x_label = "Acoplamento Arquitetural Médio (Fan-Out / Módulos Importados)"
    else:
        x_col = 'ast_sim'
        x_label = "Similaridade Estrutural Sintática Média (AST)"

    y_col = 'overall_closeness' if 'overall_closeness' in data.columns else 'text_sim'
    clean = data[[x_col, y_col, 'resolver_type']].dropna()

    models = ['AI_light', 'AI_medium', 'AI_advanced']

    x_std_all = clean[x_col].std() if not clean.empty else 0
    y_std_all = clean[y_col].std() if not clean.empty else 0

    if len(clean) >= 3 and x_std_all > 1e-4 and y_std_all > 1e-4:
        slope, intercept, r_val, p_val, _ = stats.linregress(clean[x_col], clean[y_col])
        x_line = np.linspace(clean[x_col].min(), clean[x_col].max(), 100)
        y_line = slope * x_line + intercept
        plt.plot(x_line, y_line, color='#D32F2F', linestyle='--', linewidth=2.0, alpha=0.85,
                 label=f"Tendência Arquitetural (r = {r_val:.3f}, p = {p_val:.2e})")

    for model in models:
        m_data = clean[clean['resolver_type'] == model]
        if m_data.empty: continue

        x_mean = m_data[x_col].mean()
        x_std = m_data[x_col].std()
        y_mean = m_data[y_col].mean()
        y_std = m_data[y_col].std()

        plt.errorbar(
            x_mean, y_mean,
            xerr=x_std if pd.notna(x_std) else 0,
            yerr=y_std if pd.notna(y_std) else 0,
            fmt=MODEL_MARKERS[model],
            color=MODEL_COLORS[model],
            ecolor=MODEL_COLORS[model],
            elinewidth=2,
            capsize=6,
            capthick=1.5,
            markersize=14,
            label=f"{MODEL_LABELS[model]} (Média ± DP)",
            markeredgecolor='black',
            markeredgewidth=1.2,
            alpha=0.95
        )

        offset_y = 6 if model != 'AI_medium' else -12
        plt.annotate(
            f"{MODEL_LABELS[model]}\n({x_mean:.2f}, {y_mean:.3f})",
            (x_mean, y_mean),
            textcoords="offset points",
            xytext=(15, offset_y),
            fontsize=9.5,
            fontweight='bold',
            color=MODEL_COLORS[model],
            bbox=dict(boxstyle='round,pad=0.25', facecolor='white', alpha=0.85, edgecolor='#cccccc')
        )

    plt.title("'Melhor Arquitetura, Melhores Resultados?'\n(Qualidade Arquitetural vs. Fidelidade da Resolução)",
              fontsize=12, fontweight='bold', pad=15)
    plt.xlabel(x_label, fontsize=10.5, labelpad=8)
    plt.ylabel("Índice Médio de Fidelidade Global (Overall Closeness) [0.0 - 1.0]", fontsize=10.5, labelpad=8)
    
    y_min = clean[y_col].min() if not clean.empty else 0.5
    plt.ylim(max(-0.03, y_min - 0.08), 1.03)
    if x_col == 'arch_quality':
        plt.xlim(0.8, 5.2)

    plt.legend(frameon=True, facecolor='white', loc='lower right', fontsize=8.5)
    plt.tight_layout()

    out_file = OUTPUT_DIR / "4_regressao_arquitetura_vs_similaridade.png"
    plt.savefig(out_file)
    plt.close()
    print(f"  [OK] Gráfico 4 salvo: {out_file.name}")

# =====================================================================
# 4. CONSOLE DE ESTATÍSTICAS CONSOLIDADAS
# =====================================================================
def print_statistics(df_meta, df_eval, df_close, df_quant, df_qual):
    print("\n" + "=" * 70)
    print("                ESTATÍSTICAS CONSOLIDADAS DO ESTUDO")
    print("=" * 70)

    def get_repos(df):
        if df.empty: return set()
        if 'repo' in df.columns: return set(df['repo'].dropna().unique())
        return set(df['scenario_id_norm'].apply(lambda x: x.split('/')[0].split('_')[0]))

    repos_qual = get_repos(df_qual)
    repos_quant = get_repos(df_quant)

    print(f"\n[1] REPOSITÓRIOS DISTINTOS:")
    print(f"  • Dados Qualitativos: {len(repos_qual)} repositórios ({', '.join(sorted(list(repos_qual))[:6])}...)")
    print(f"  • Dados Quantitativos (Testes Validados pelo Humano): {len(repos_quant)} repositórios")

    print(f"\n[2] ESTRATÉGIAS ADOTADAS POR MODELO (Base Total Qualitativa):")
    for model in ['AI_light', 'AI_medium', 'AI_advanced']:
        sub = df_qual[df_qual['resolver_type'] == model]
        tot = len(sub)
        print(f"\n  ► {MODEL_LABELS[model]} (Total de resoluções avaliadas: {tot}):")
        if tot == 0:
            print("    Sem dados de estratégia.")
            continue
        if 'res_strategy' in sub.columns and sub['res_strategy'].notna().any():
            for st, cnt in sub['res_strategy'].value_counts().items():
                print(f"    - {st:9}: {(cnt/tot)*100:5.1f}% ({cnt})")

    print(f"\n[3] VOLUMETRIA GERAL:")
    total_conflitos = df_qual['scenario_id_norm'].nunique()
    total_testes = int(df_quant['tests_total'].sum()) if not df_quant.empty and 'tests_total' in df_quant else 0
    total_passou = int(df_quant['tests_passed'].sum()) if not df_quant.empty and 'tests_passed' in df_quant else 0

    print(f"  • Conflitos de Merge Únicos Analisados: {total_conflitos}")
    print(f"  • Total de Resoluções de IA Avaliadas: {len(df_qual)}")
    print(f"  • Testes Unitários Reais Executados:   {total_testes:,}")
    print(f"  • Testes Unitários Aprovados:          {total_passou:,}")

    if not df_meta.empty and 'raw_loc' in df_meta.columns:
        print(f"  • Total de Linhas de Código (LOC):     {int(df_meta['raw_loc'].sum()):,} linhas")
        if 'conf_loc' in df_meta.columns:
            print(f"  • Linhas Efetivamente em Conflito:     {int(df_meta['conf_loc'].sum()):,} linhas")

    print("\n" + "=" * 70 + "\n")

def main():
    df_meta, df_eval, df_close, df_quant, df_qual = load_data()
    print("Gerando gráficos revisados com base completa e unificada...")
    plot_quadrant_summary(df_quant)
    plot_stacked_failure_modes(df_quant)
    plot_radar_criteria(df_qual)
    plot_regression_architecture_similarity(df_qual, df_meta)
    print_statistics(df_meta, df_eval, df_close, df_quant, df_qual)

if __name__ == "__main__":
    main()