# A evolução do 14 CFR § 25.571
## *Damage-tolerance and fatigue evaluation of structure* — 58 anos de aprendizado regulatório

> **Documento gerado a partir da base RAG do projeto (Part 25)**, usando exclusivamente os índices
> `far_sections`, `far_catalog`, `nprm` e `relacoes_far_nprm`. As citações regulatórias são transcrições
> dos textos capturados do DRS. Os vínculos a acidentes históricos estão marcados como
> **[GANCHO — fonte externa a capturar]**: são de conhecimento consolidado do domínio, mas **ainda não
> existem como dado estruturado na base** — precisam ser validados e, idealmente, capturados de fontes
> de investigação (NTSB/AAIB/ARAC) num doctype futuro.

---

## Sumário executivo

A seção § 25.571 é, provavelmente, o requisito estrutural mais didático do Part 25 para se entender como
a regulação aeronáutica **aprende com a experiência** — frequentemente, com a tragédia. Em 58 anos
(1965–2023), a seção passou por **10 versões**. Mais importante que o número: ela atravessou **três
mudanças de paradigma de engenharia**, cada uma rastreável a um conjunto de descobertas — e, em vários
casos, a acidentes específicos que expuseram a insuficiência da filosofia então vigente.

A trajetória, em uma frase: a seção saiu de *"projete para não fadigar"* (safe-life), passou por
*"assuma que vai falhar e garanta que a estrutura tolera a falha"* (fail-safe / damage-tolerance), e
chegou a *"prove, por ensaio em escala real, até quando a frota inteira está livre de trincas
generalizadas"* (widespread fatigue damage e limite de validade — LOV).

| # | Emenda | Vigência | Título | NPRM | Docket | Marco conceitual |
|---|--------|----------|--------|------|--------|------------------|
| 1 | Initial | 1965-02-01 | Fatigue evaluation of flight structure | 64-28 | 5066 | Nasce com fadiga + fail-safe |
| 2 | 25-10 | 1966-10-10 | *(idem)* | 65-40 | 7068 | + Fadiga **sônica** (era do jato) |
| 3 | 25-23 | 1970-05-08 | *(idem)* | 68-18 | 9079 | Refino de cargas de pressurização |
| 4 | **25-45** | **1978-12-01** | **Damage-tolerance and fatigue evaluation** | **77-15** | 16280 | **Virada para damage-tolerance** |
| 5 | 25-54 | 1980-10-14 | *(idem)* | 74-5C | — | Ajuste (Airworthiness Review) |
| 6 | 25-72 | 1990-08-20 | *(idem)* | 84-21 | 24344 | Revisão ampla pós-anos 80 |
| 7 | 25-86 | 1996-03-11 | *(idem)* | 94-29 | 27902 | Cargas de rajada discreta |
| 8 | **25-96** | **1998-03-31** | *(idem)* | **93-9** | 27358 | **Widespread Fatigue Damage entra na regra** |
| 9 | **25-132** | **2011-01-14** | *(idem)* | 93-9 | 27358 | **LOV nasce aqui (WFD Final Rule)** |
| 10 | 25-148 | 2023-01-18 | *(idem)* | *(s/ vínculo)* | — | Refino de redação do LOV/WFD |

---

## Era 1 — A filosofia da fadiga e do *fail-safe* (1965–1970)

### O que a regra dizia

A versão **Initial (1965)** estruturava a avaliação em torno de duas alternativas, oferecidas como
caminhos mutuamente substituíveis no parágrafo (a): o operador escolhia avaliar a estrutura *ou* pela
**resistência à fadiga** (b), *ou* pela **resistência fail-safe** (c).

O parágrafo (b), *Fatigue strength*, exigia demonstrar — por análise, ensaio, ou ambos — que a estrutura
suportava *"the repeated loads of variable magnitude expected in service"*. Já o parágrafo (c),
*Fail safe strength*, introduzia a ideia que dominaria a era: mesmo após *"fatigue failure or obvious
partial failure of a single principal structural element"*, a estrutura remanescente deveria suportar um
conjunto definido de cargas estáticas (fator de manobra 2.0 em Vc, cargas de rajada a Vb/Vc/Vd etc.).

O conceito-chave aqui é **"single principal structural element"** — a falha de **um** elemento. A premissa
de engenharia era: se você projetar de modo que a falha de qualquer elemento isolado seja tolerada pela
redundância da estrutura, o avião é seguro. É a filosofia *fail-safe* clássica dos anos 1960.

### O pano de fundo histórico

> **[GANCHO — fonte externa a capturar | correção do especialista]** **A filosofia fail-safe que a
> § 25.571 Initial (1965) já traz NÃO nasce no Part 25 — ela é herdada do CAR 4** (Civil Air Regulations,
> antecessor do Part 25). A transição **safe-life → fail-safe** ocorreu ainda na era CAR, motivada
> diretamente pelos desastres do **de Havilland Comet** (1953–1954): um avião de filosofia **safe-life**
> cuja falha de fadiga catastrófica — iniciada em cantos de aberturas da fuselagem pressurizada — provou
> que *errar a premissa safe-life é catastrófico*. A lição: não basta estimar uma vida segura; é preciso
> que a estrutura **tolere a falha**. O texto Initial de 1965 já reflete o aprendizado no item (b)(3), que
> exige o **ensaio de pressurização cíclica da cabine** (*"the cabin... must be cycle-pressure tested"*).
>
> **Implicação para o projeto:** a verdadeira origem desta seção está no **CAR 4**, não no Part 25. O
> doctype **CAR** (na lista de captura) é onde mora a pré-história — sem ele, a base começa a narrativa no
> meio. A transição safe-life→fail-safe provavelmente deve ser contada a partir do texto CAR 4, não da
> § 25.571 Initial.

### O que mudou em 25-10 (1966) — a era do jato

A emenda **25-10**, motivada pelo NPRM **65-40** (cujo título capturado é, justamente,
*"Sonic Fatigue Evaluation"*), acrescentou o parágrafo **(d) Sonic fatigue strength**, aplicável
especificamente a *"turbojet powered airplanes"*. O texto novo exigia demonstrar que *"sonic fatigue
cracks are not probable"* ou que a falha catastrófica por elas não é provável.

A leitura de engenharia é direta: a entrada em serviço dos jatos comerciais trouxe um modo de falha que os
aviões a hélice não conheciam — a **fadiga acústica** induzida pelo campo de pressão sonora dos motores a
jato sobre painéis da fuselagem traseira e empenagem. A regra reagiu ao novo estado da arte da propulsão.

### 25-23 (1970) — refino das cargas de pressurização

A emenda **25-23** (NPRM 68-18) reorganizou as cargas finais num novo parágrafo (e), separando o
tratamento da cabine pressurizada e introduzindo o fator de **1.33 sobre a pressão de cabine** aplicado
isoladamente. É refinamento incremental — a filosofia (fadiga + fail-safe alternativos) permanece intacta.

---

## Era 2 — A virada para *Damage-Tolerance* (1978): a emenda 25-45

Esta é **a** mudança. Tudo antes dela é pré-história; tudo depois é refinamento dela.

### A mudança no título e na cláusula geral

O título da seção muda de *"**Fatigue** evaluation of flight structure"* para
*"**Damage-tolerance and fatigue** evaluation of structure"*. E o parágrafo (a), que antes oferecia fadiga
**ou** fail-safe como alternativas, passa a abrir com uma declaração de objetivo radicalmente diferente:

> *"An evaluation of the strength, detail design and fabrication must show that catastrophic failure due to
> **fatigue, corrosion, or accidental damage**, will be avoided throughout the operational life of the
> airplane."* — § 25.571(a), Amdt 25-45

Três rupturas de uma vez:

1. **De "um elemento" para "dano".** A premissa deixa de ser "tolere a falha de um elemento principal" e
   passa a ser "tolere **dano**" — qualquer dano. O parágrafo (b), agora chamado
   *"Damage-tolerance (fail-safe) evaluation"*, exige a *"determination of the probable locations and modes
   of damage due to fatigue, corrosion, or accidental damage."* Não basta mais redundância: é preciso
   **mapear onde a estrutura vai trincar, prever como a trinca cresce, e garantir resistência residual**.

2. **Corrosão e dano acidental entram explicitamente.** A regra reconhece que estruturas não falham só por
   fadiga limpa de projeto — falham por corrosão e por dano de operação (impactos, manuseio em solo).

3. **A inspeção vira parte do requisito.** O item (a)(3) introduz algo novo e profundo:
   *"inspections or other procedures must be established as necessary to prevent catastrophic failure, and
   must be included in the maintenance manual required by Sec. 25.1529."* Damage-tolerance **só funciona**
   se o dano for detectado em serviço antes de ser crítico — então a regra passa a **exigir o programa de
   inspeção como condição de certificação**, ligando-se à § 25.1529 (Instructions for Continued
   Airworthiness). Note: aqui nasce o elo § 25.571 ↔ § 25.1529 que o agente pode percorrer no grafo.

### O *safe-life* vira a exceção

Brilhante inversão de ônus: o parágrafo (c), *"Fatigue (safe-life) evaluation"*, passa a dizer que a
avaliação safe-life **só é permitida** *"if the applicant establishes that their application [of
damage-tolerance] for particular structure is impractical."* O que antes era um dos dois caminhos iguais
agora é a saída de emergência para quando damage-tolerance for impraticável (tipicamente, trens de pouso e
peças onde não há como inspecionar). A filosofia padrão passou a ser damage-tolerance.

### O *discrete source damage* — parágrafo (e)

A 25-45 ainda criou o parágrafo (e), *"Damage-tolerance (discrete source) evaluation"*, exigindo que o
avião complete o voo após dano de **fonte discreta**: impacto de ave de 4 libras, impacto de pá de hélice
ou de fan, falha não-contida de motor, falha não-contida de máquina rotativa de alta energia. É o
reconhecimento de que certos eventos súbitos (não-fadiga) também precisam ser tolerados.

### O elo com a orientação (Advisory Circular)

O texto da 25-45 cita explicitamente: *"Advisory Circular AC No. 25.571-1 contains guidance information
relating to the requirements of this section."* — a primeira aparição, no corpo da regra, do AC que ensina
*como* cumprir o requisito. **[GANCHO — doctype AC a capturar]**: a captura do doctype AC vai materializar
este elo regra↔orientação, que hoje aparece só como texto solto.

### O pano de fundo histórico

> **[GANCHO — fonte externa a capturar | correção do especialista]** **O damage-tolerance NÃO nasce na
> aviação civil — nasce na USAF.** O conceito foi desenvolvido pelos militares norte-americanos por volta
> de **1970–1971**, motivado por um acidente de **F-104** (um caça de filosofia safe-life cuja falha
> estrutural expôs os limites da abordagem). A aviação civil **adotou depois**: ao longo dos anos 1970,
> com eventos civis adicionais — como **Lusaka (1977)**, a perda do estabilizador horizontal de um Boeing
> 707 por fadiga — e ampla discussão na comunidade estrutural, a comunidade civil concluiu que
> damage-tolerance era o caminho. A **Amdt 25-45 (1978)**, motivada pelo NPRM 77-15 (*Airplane Fatigue
> Regulatory Review*), é o ponto em que o **Part 25 ratifica** um paradigma já amadurecido fora dele — não
> o inventa. A mecânica da fratura (crescimento de trinca, resistência residual) já estava madura o
> suficiente para tornar o conceito exigível em regra civil.
>
> *(Nota de validação: confirmar a identificação exata do acidente de F-104 e a referência ao trabalho da
> USAF — provavelmente ligado ao desenvolvimento do MIL-A-83444 / damage tolerance requirements — e
> confirmar Lusaka como o evento 707/estabilizador. São candidatos a entrar na camada de investigação.)*

---

## Era 3 — *Widespread Fatigue Damage* e a maturação (1990–2011)

### 25-72 (1990) e 25-86 (1996)

A **25-72** (NPRM 84-21, um amplo *"Special Review"* da aeronavegabilidade) e a **25-86** (NPRM 94-29,
*"Revised Discrete Gust Load Design Requirements"*) refinaram as condições de carga de resistência residual
e a avaliação de fonte discreta. São emendas de consolidação — não mudam a filosofia, ajustam parâmetros.

### 25-96 (1998) — o ponto de virada silencioso: *Widespread Fatigue Damage*

Esta é a segunda mudança verdadeiramente conceitual da era moderna, e é fácil passar batido porque o
título não muda. Mas o texto do parágrafo (b), motivado pelo NPRM **93-9** (*"Fatigue Evaluation of
Structure"*), introduz:

> *"Special consideration for **widespread fatigue damage** must be included where the design is such that
> this type of damage could occur. It must be demonstrated with sufficient **full-scale fatigue test
> evidence** that widespread fatigue damage will not occur within the design service goal of the airplane."*
> — § 25.571(b), Amdt 25-96

E acrescenta a possibilidade de o certificado de tipo ser emitido **antes** de concluído o ensaio de fadiga
em escala real, desde que haja um plano aprovado e que nenhum avião opere além do número de ciclos
acumulados no corpo de prova de ensaio.

A novidade conceitual é o **Widespread Fatigue Damage (WFD)**: não a trinca isolada que o fail-safe
clássico tolera, mas a **degradação simultânea de múltiplos sítios** que pode anular a redundância
fail-safe inteira de uma vez. A regra passa a exigir **prova por ensaio em escala real** de que o WFD não
ocorrerá dentro da meta de vida — um nível de exigência que só fazia sentido depois de a indústria ter
visto o que o envelhecimento de frota realmente provoca.

A 25-96 também adicionou *"manufacturing defects"* à lista de causas no parágrafo (a) (antes era só
fatigue, corrosion, accidental damage) e detalhou os **limiares de inspeção** (inspection thresholds)
baseados em análise de crescimento de trinca a partir de um *"initial flaw of the maximum probable size"*,
distinguindo estrutura de caminho único de estrutura fail-safe de múltiplos caminhos.

### O pano de fundo histórico — o acidente que está por trás de tudo isto

> **[GANCHO — fonte externa a capturar — ALTA PRIORIDADE]** O conceito de **Widespread Fatigue Damage** na
> regra é a resposta direta ao voo **Aloha Airlines 243 (28 de abril de 1988)**: um Boeing 737-200 que
> perdeu cerca de 5,5 m do teto da fuselagem em cruzeiro a 24.000 ft e pousou com a estrutura aberta. A
> investigação do NTSB identificou **multiple-site damage (MSD)** — múltiplas trincas de fadiga pequenas
> em juntas rebitadas adjacentes que se uniram (*link-up*), exatamente o mecanismo que a redundância
> fail-safe clássica não cobria. O Aloha foi o gatilho do programa de **Aging Aircraft** da FAA, e a
> resposta regulatória de longo prazo passa por: (a) a entrada do WFD na § 25.571 via Amdt 25-96 (1998);
> e (b) a posterior regra de **Limit of Validity / Aging Airplane Safety**, que culmina na Amdt 25-132 e,
> sobretudo, na 25-148. **Sem este vínculo, a base não explica o "porquê" da mudança de 1998 — apenas o
> "o quê".** Este é o exemplo mais forte de por que capturar a camada de acidentes/investigação é valioso
> para certificação.
>
> *(Nota de validação para o especialista: confirmar se a base de certificação que originou o 93-9/Amdt
> 25-96 cita formalmente o Aloha e o relatório NTSB AAR-89/03, e se o trabalho do Airworthiness Assurance
> Working Group / ARAC aparece como motivador — isso definiria como modelar a aresta acidente→NPRM→emenda.)*

### 25-132 (2011)

A **25-132** (mesmo docket 27358 / NPRM 93-9 da 25-96) consolida a abordagem de WFD e ajusta a redação,
sem ruptura conceitual. O texto cresce de ~7,4 mil para ~7,8 mil caracteres — sinal de detalhamento
progressivo.

---

## Era 4 — O *Limit of Validity* (LOV): origem na 25-132 (2011), vigente na 25-148

**O LOV nasce na Amdt 25-132 (2011)** — a emenda do *Widespread Fatigue Damage Final Rule* — e não na
versão atual. Confirmado no texto capturado: a expressão *"limit of validity... hereafter referred to as
LOV"* já está presente na 25-132, com redação praticamente idêntica à da 25-148. A versão vigente (25-148,
2023) **herda e refina** o conceito. O texto do item (a)(3) — já desde a 25-132 — exige:

> *"The **limit of validity** of the engineering data that supports the structural maintenance program
> (hereafter referred to as LOV), stated as a number of total accumulated flight cycles or flight hours or
> both... must also be included in the Airworthiness Limitations section of the Instructions for Continued
> Airworthiness required by § 25.1529."* — § 25.571(a)(3), Amdt 25-148

E o parágrafo (b) amarra o LOV ao WFD de forma explícita: *"An LOV must be established that corresponds to
the period of time... during which it is demonstrated that widespread fatigue damage will not occur in the
airplane structure. This demonstration must be by full-scale fatigue test evidence."*

Há ainda um endurecimento técnico notável: quando o TC é emitido antes do ensaio completo, o limite
operacional provisório cai para **metade** (*"1/2 the number of cycles accumulated on the fatigue test
article"*) do número de ciclos do corpo de prova — onde a 25-96 permitia operar até o número **integral**
de ciclos do artigo de ensaio. A margem dobrou.

A leitura: o LOV é o ponto de chegada lógico de toda a saga. Se o WFD (1998, Amdt 25-96) reconheceu que a frota
envelhece e degrada em múltiplos sítios, o LOV (2011, Amdt 25-132) responde *"então cada projeto deve declarar até
quando seus dados de engenharia garantem ausência de WFD"* — um **prazo de validade estrutural** explícito,
auditável, na seção de limitações de aeronavegabilidade.

> **[GANCHO — fonte externa a capturar]** O LOV é a tradução, em requisito de projeto (Part 25), do arco
> regulatório de **Aging Aircraft / Aviation Safety** que vem desde o Aloha. Vale registrar a conexão com a
> regra operacional/continuada correspondente (a chamada *Aging Airplane Safety Final Rule* e o
> *Widespread Fatigue Damage Final Rule* de 2010–2011), que estabeleceram a obrigação de LOV para a frota
> existente. **Observação de dado:** na nossa base, a 25-148 está com `nprm_notice = None` — o vínculo ao
> NPRM que a motivou não veio preenchido no metadado do FAR (padrão das emendas recentes em formato
> `CFR_`). É um item concreto a complementar no enriquecimento.

---

## Linha causal consolidada (o que o agente deveria conseguir narrar)

```
Comet (1953-54)  ─────►  safe-life é insuficiente; fadiga de fuselagem pressurizada é mortal
   │                     └─► transição safe-life→fail-safe JÁ NO CAR 4 (pré-Part 25)
   │                     └─► § 25.571 Initial (1965) HERDA fail-safe + ensaio de pressurização cíclica
   │
Era do jato (1960s) ──►  fadiga acústica
   │                     └─► Amdt 25-10 (1966): parágrafo (d) sonic fatigue [NPRM 65-40]
   │
Maturação da mecânica da fratura +
envelhecimento de frota (1970s) ──► fail-safe "de um elemento" é insuficiente
   │                     └─► Amdt 25-45 (1978): VIRADA para damage-tolerance [NPRM 77-15]
   │                         + inspeção obrigatória (elo § 25.1529) + AC 25.571-1
   │
Aloha 243 (1988) ─────►  multiple-site damage / widespread fatigue damage
   │                     └─► Amdt 25-96 (1998): WFD entra na regra + full-scale test [NPRM 93-9]
   │                     └─► Amdt 25-132 (2011): consolidação
   │
Aging Aircraft / WFD Final Rule (2010-11) ──► prazo de validade estrutural
                         └─► Amdt 25-132 (2011): LOV NASCE AQUI + WFD por full-scale test
                         └─► Amdt 25-148 (2023): herda e refina a redação do LOV
```

As setas sólidas que partem de **emendas e NPRMs** já existem na base (vêm de `far_sections` +
`relacoes_far_nprm`). As setas que partem de **acidentes** são os ganchos a capturar.

---

## O que este exercício comprova sobre a arquitetura

1. **A recuperação foi estrutural, não semântica.** Toda a espinha deste documento — as 10 versões, as
   datas, os NPRMs de cada salto, os textos integrais — veio de *navegação determinística* do grafo
   (`section → versões → nprm_notice → texto do NPRM`). Não houve busca vetorial. Isso confirma a tese: com
   o arcabouço bem estruturado, o trabalho de localizar e conectar já está feito; o modelo entra apenas
   para **interpretar e redigir**. A vetorização é a porta de entrada para perguntas difusas, não o motor
   da resposta.

2. **A base entrega o "o quê" e o "quando" com precisão de fonte primária** — texto regulatório real,
   cláusula a cláusula, com amendment e data efetiva corretos.

3. **A base ainda não entrega o "porquê histórico"** — os acidentes (Comet, Aloha) que tornam a evolução
   *compreensível* para fins de certificação. Eles são o gancho mais valioso a preencher, e este documento
   marca exatamente onde cada um entra.

### Lacunas concretas identificadas (lista de trabalho)

| Lacuna | Onde apareceu | Ação sugerida |
|--------|---------------|---------------|
| Vínculo NPRM da 25-148 ausente (`nprm_notice = None`) | Era 4 | Enriquecer: emendas formato `CFR_` recentes |
| Elo § 25.571 ↔ AC 25.571-1 só como texto | Era 2 | Capturar doctype **AC** e ligar no grafo |
| **Pré-história no CAR 4** (origem do fail-safe) | Era 1 | **Capturar doctype CAR** — a narrativa começa lá, não no Part 25 |
| Acidentes (Comet, Aloha, F-104, Lusaka) não existem como dado | Eras 1, 2, 3 | Capturar/curar camada de **investigação** (NTSB/USAF/ARAC) |
| Origem militar (USAF/F-104) do damage-tolerance | Era 2 | Curar na camada de investigação; é contexto externo à FAA |
| Elo § 25.571 ↔ § 25.1529 (ICA/inspeção) | Era 2 | Já capturável: ambas estão em `far_sections` — criar aresta intra-FAR |
| Elo § 25.571 → WFD Final Rule / Aging Aircraft | Era 4 | Cruzar por docket quando capturar as regras operacionais |

---

*Documento gerado pelo pipeline RAG do projeto Part 25 e **revisado por especialista de domínio** (correções
incorporadas: origem do fail-safe no CAR 4; origem do damage-tolerance na USAF/F-104 + Lusaka; LOV nascendo
na Amdt 25-132, não na 25-148). Fontes de dados: índices locais `far_sections`,
`far_catalog`, `nprm`, `relacoes_far_nprm` (captura DRS via API oficial). Trechos entre aspas são
transcrições do texto regulatório capturado. Itens **[GANCHO]** dependem de fontes ainda não incorporadas
e devem ser validados pelo especialista de domínio antes de uso em contexto de certificação.*
