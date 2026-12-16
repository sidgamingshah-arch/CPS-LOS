"""The everyday vocabulary the screen (`screen.py`) measures names against.

A phrase in a sector guide is a company's name only when it holds a word that
is no everyday word: "Housing Finance Company" and "The Working Group" are
ordinary guidance, "National Fabrikam Company" is a name. These lists say
which words are everyday words. They were written for this platform, from
general knowledge of English and of credit papers; nothing was downloaded.

- `GENERAL`: the commonest words of English, about 3,000 of them.
- `BUSINESS`: the words of credit, finance, accounting, regulation, industry
  sectors and operations, place and community adjectives, places, months and
  the abbreviations Indian and Gulf papers use inside company names ("Inds.",
  "Mfg.", "Engg."). A person's name is measured against this list only, not
  against `GENERAL`, because surnames are often ordinary English words.
- `PLACES`: countries, nationalities, regions and cities (part of
  `BUSINESS`). A legal form after nothing but these is a kind of company
  ("a UAE LLC", "an Indian Pvt Ltd company"), not a name.
- `ACRONYMS`: finance, sector and regulator acronyms ("DSCR", "NBFC", "SPV"),
  never learnt as a name and never a name's distinctive word. The capitals
  spelling of a mixed-case legal form that is one of them is no legal form:
  "SPA" is a sale and purchase agreement and "BHD" a currency, not "SpA" or
  "Bhd".
- `NAME_ABBREVIATIONS`: the abbreviations of `BUSINESS` that names carry,
  with "St." and the like; a full stop after one ends no sentence.

All words are in lower case except `ACRONYMS`. Plurals and the usual endings
are matched by the screen itself, so most words appear in one form only.

Each list also takes the words of the same kind in `market_words.py` (the
places, institutions and finance words of the bank's markets). `PLACE_PHRASES`,
`INSTITUTIONS` and `DESCRIPTORS` come from there, with the few words the
screen's own rules name here (a kind of company, a name led by a place).
"""
from __future__ import annotations

from cam.services.document.knowledge import market_words as _m


def _words(*blocks: str) -> frozenset[str]:
    return frozenset(w for block in blocks for w in block.split())


def _phrases(*blocks: str) -> frozenset[str]:
    return frozenset(" ".join(line.split()) for block in blocks
                     for line in block.splitlines() if line.strip())


GENERAL = _words("""
a abandon ability able about above abroad absence absolute absolutely absorb abuse academic
accept acceptable access accident accompany accord according account accurate accuse achieve
achievement acid acknowledge acquire across act action active activist activity actor actual
actually adapt add addition additional address adequate adjust administration admire admission
admit adopt adult advance advanced advantage adventure advertise advertising advice advise
adviser advocate affair affect afford afraid after afternoon afterwards again against age
agency agenda agent aggressive ago agree agreement agricultural ahead aid aim air aircraft
airline airport alarm album alcohol alike alive all alliance allow ally almost alone along
alongside already also alter alternative although altogether always amazing ambition among
amount analyse analyze analysis analyst ancient and anger angle angry animal anniversary
announce announcement annual another answer anticipate anxiety anxious any anybody anymore
anyone anything anyway anywhere apart apartment apparent apparently appeal appear appearance
apple application apply appoint appointment appreciate approach appropriate approval approve
approximately architect architecture area argue argument arise arm armed army around arrange
arrangement arrest arrival arrive art article artist artistic as aside ask asleep aspect
assault assess assessment asset assign assist assistance assistant associate association
assume assumption assure at atmosphere attach attack attempt attend attention attitude attorney
attract attraction attractive audience author authority automatic available average avoid
award aware awareness away awful
baby back background bad badly bag balance ball ban band bank bar barely barrier base basic
basically basis basket bath battery battle bay be beach bear beat beautiful beauty because
become bed bedroom beer before begin beginning behalf behave behaviour behavior behind being
belief believe bell belong below belt bench bend beneath benefit beside besides best bet better
between beyond bicycle big bike bill billion bind biological bird birth birthday bit bite bitter
black blade blame blank blanket blind block blood blow blue board boat body bomb bond bone
bonus book boom boot border born borrow boss both bother bottle bottom bound boundary bowl box
boy brain branch brand brave bread break breakfast breast breath breathe brick bridge brief
briefly bright brilliant bring broad broadcast broken brother brown brush budget build building
bullet bunch burden burn burst bus business busy but butter button buy buyer by
cabin cabinet cable cake calculate call calm camera camp campaign can cancel cancer candidate
cap capable capacity capital captain capture car carbon card care career careful carefully
cargo carry case cash cast castle cat catch category cause cell central centre center century
ceremony certain certainly chain chair chairman challenge chamber champion championship chance
change channel chapter character characteristic charge charity chart chase cheap check cheese
chemical chest chicken chief child childhood chip chocolate choice choose church cigarette
circle circumstance cite citizen city civil claim class classic classroom clean clear clearly
client climate climb clinic clock close closely clothes cloud club clue cluster coach coal
coalition coast coat code coffee cognitive cold collapse colleague collect collection
collective college colonial colour color column combination combine come comedy comfort
comfortable command commander comment commercial commission commit commitment committee common
communicate communication community company compare comparison compete competition competitive
competitor complain complaint complete completely complex component compose composition
comprehensive computer concentrate concentration concept concern concerned concert conclude
conclusion concrete condition conduct conference confidence confident confirm conflict confront
confusion congress connect connection conscious consensus consequence conservative consider
considerable consideration consist consistent constant constantly constitute constitutional
construct construction consult consumer consumption contact contain container contemporary
content contest context continent continue continuous contract contrast contribute
contribution control controversial controversy convention conventional conversation convert
conviction convince cook cookie cool cooperation cope copy core corner corporate correct cost
cottage cotton could council count counter country county couple courage course court cousin
cover coverage cow crack craft crash crazy cream create creation creative creature credit crew
crime criminal crisis criteria critic critical criticism criticize criticise crop cross crowd
crucial cry cultural culture cup cure curious currency current currently curriculum customer
cut cycle
dad daily damage dance danger dangerous dare dark data database date daughter day dead deadline
deal dealer dear death debate debt decade decide decision deck declare decline decrease deep
deeply defeat defence defense defend defendant define definitely definition degree delay deliver
delivery demand democracy democratic demonstrate demonstration deny department depend dependent
deposit depression depth deputy derive describe description desert deserve design designer
desire desk desperate despite destroy destruction detail detailed detect determine develop
developing development device devote dialogue die diet differ difference different differently
difficult difficulty dig digital dimension dinner direct direction directly director dirt dirty
disability disagree disappear disaster discipline discount discourse discover discovery
discrimination discuss discussion disease dish dismiss disorder display dispute distance
distant distinct distinction distinguish distribute distribution district diverse diversity
divide division divorce doctor document dog domestic dominant dominate door double doubt down
downtown dozen draft drag drama dramatic dramatically draw drawing dream dress drink drive
driver drop drug dry due during dust duty
each eager ear early earn earnings earth ease easily east eastern easy eat economic economics
economist economy edge edition editor educate education educational educator effect effective
effectively efficiency efficient effort egg eight either elderly elect election electric
electricity electronic element elementary eliminate elite else elsewhere email embrace emerge
emergency emission emotion emotional emphasis emphasize employ employee employer employment
empty enable encounter encourage end enemy energy enforcement engage engine engineer
engineering enhance enjoy enormous enough ensure enter enterprise entertainment entire entirely
entrance entry environment environmental episode equal equally equipment equity era error escape
especially essay essential essentially establish establishment estate estimate etc ethics
ethnic evaluate evaluation even evening event eventually ever every everybody everyday everyone
everything everywhere evidence evil evolution evolve exact exactly exam examination examine
example exceed excellent except exception exchange exciting executive exercise exhibit
exhibition exist existence existing expand expansion expect expectation expense expensive
experience experiment expert explain explanation explode explore explosion expose exposure
express expression extend extension extensive extent external extra extraordinary extreme
extremely eye
fabric face facility fact factor factory faculty fade fail failure fair fairly faith fall false
familiar family famous fan fantasy far farm farmer fashion fast fat fate father fault favour
favor favourite favorite fear feature federal fee feed feel feeling fellow female fence few
fewer fibre fiber fiction field fifteen fifth fifty fight fighter fighting figure file fill film
final finally finance financial find finding fine finger finish fire firm first fish fishing fit
fitness five fix flag flame flat flavour flee flesh flight float floor flow flower fly focus
folk follow following food foot football for force foreign forest forever forget form formal
format formation former formula forth fortune forward found foundation founder four fourth frame
framework free freedom freeze frequency frequent frequently fresh friend friendly friendship
from front fruit frustration fuel full fully fun function fund fundamental funding funeral funny
furniture furthermore future
gain gallery game gang gap garage garden gas gate gather gaze gear gender gene general
generally generate generation genetic gentleman gently genuine gesture get ghost giant gift girl
give given glad glance glass global glove go goal god gold golden golf good goods government
governor grab grade gradually graduate grain grand grandfather grandmother grant grass grave grey
gray great greatest green grocery ground group grow growing growth guarantee guard guess guest
guide guideline guilty gun guy
habit habitat hair half hall hand handful handle hang happen happy hard hardly hat hate have he
head headline headquarters health healthy hear hearing heart heat heaven heavily heavy height
hello help helpful her here heritage hero herself hide high highlight highly highway hill him
himself hip hire his historian historic historical history hit hold hole holiday holy home
homeless honest honey honour honor hope horizon horror horse hospital host hot hotel hour house
household housing how however huge human humour humor hundred hungry hunter hunting hurt husband
hypothesis
ice idea ideal identification identify identity ideology if ignore ill illegal illness
illustrate image imagination imagine immediate immediately immigrant immigration impact
implement implication imply import importance important impose impossible impress impression
impressive improve improvement in incentive incident include including income incorporate
increase increased increasing increasingly incredible indeed independence independent index
indicate indication individual industrial industry infant infection inflation influence inform
information ingredient initial initially initiative injury inner innocent innovation input
inquiry inside insight insist inspire install instance instead institution institutional
instruction instructor instrument insurance intellectual intelligence intend intense intensity
intention interaction interest interested interesting internal international internet interpret
interpretation intervention interview into introduce introduction invasion invest investigate
investigation investigator investment investor invite involve involved involvement iron island
issue it item its itself
jacket jail job join joint joke journal journalist journey joy judge judgment judgement juice
jump junior jury just justice justify
keep key kick kid kill killer killing kind king kiss kitchen knee knife knock know knowledge
lab label labour labor laboratory lack lady lake land landscape language lap large largely last
late later latter laugh launch law lawn lawsuit lawyer lay layer lead leader leadership leading
leaf league lean learn learning least leather leave lecture left leg legacy legal legend
legislation legitimate lemon length less lesson let letter level liberal library licence license
lie life lifestyle lifetime lift light like likely limit limitation limited line link lip list
listen literally literary literature little live living load loan local locate location lock
long look loose lose loss lost lot lots loud love lovely lover low lower luck lucky lunch lung
machine mad magazine mail main mainly maintain maintenance major majority make maker male mall
man manage management manager manner manufacturer manufacturing many map margin mark market
marketing marriage married marry mask mass massive master match material math matter maximum may
maybe mayor me meal mean meaning meanwhile measure measurement meat mechanism media medical
medication medicine medium meet meeting member membership memory mental mention menu mere merely
mess message metal meter metre method middle might mild military milk million mind mine minister
minor minority minute miracle mirror miss missile mission mistake mix mixture mode model moderate
modern modest moment money monitor month mood moon moral more moreover morning mortgage most
mostly mother motion motivation motor mount mountain mouse mouth move movement movie much
multiple murder muscle museum music musical musician must mutual my myself mystery myth
name narrative narrow nation national native natural naturally nature near nearby nearly
necessarily necessary neck need negative negotiate negotiation neighbour neighbor neighbourhood
neither nerve nervous net network never nevertheless new newly news newspaper next nice night
nine no nobody nod noise nomination none nonetheless nor normal normally north northern nose not
note nothing notice notion novel now nowhere nuclear number numerous nurse nut
object objective obligation observation observe observer obtain obvious obviously occasion
occasionally occupation occupy occur ocean odd odds of off offence offense offensive offer office
officer official often oil ok okay old olympic on once one ongoing onion online only onto open
opening operate operating operation operator opinion opponent opportunity oppose opposite
opposition option or orange order ordinary organic organisation organization organise organize
orientation origin original originally other others otherwise ought our ourselves out outcome
outside oven over overall overcome overlook owe own owner
pace pack package page pain painful paint painter painting pair pale palm pan panel pant paper
parent park parking part participant participate participation particular particularly partly
partner partnership party pass passage passenger passion past patch path patient pattern pause
pay payment peace peak peer penalty people pepper per perceive percentage perception perfect
perfectly perform performance perhaps period permanent permission permit person personal
personality personally personnel perspective persuade pet phase phenomenon philosophy phone
photo photograph photographer phrase physical physically physician piano pick picture pie piece
pile pilot pine pink pipe pitch place plan plane planet planning plant plastic plate platform
play player please pleasure plenty plot plus pocket poem poet poetry point pole police policy
political politically politician politics poll pollution pool poor pop popular population porch
port portion portrait portray pose position positive possess possibility possible possibly post
pot potato potential potentially pound pour poverty powder power powerful practical practice
practise pray prayer precisely predict prefer preference pregnancy pregnant preparation prepare
prescription presence present presentation preserve president presidential press pressure
pretend pretty prevent previous previously price pride priest primarily primary prime principal
principle print prior priority prison prisoner privacy private probably problem procedure
proceed process produce producer product production profession professional professor profile
profit program programme progress project prominent promise promote prompt proof proper properly
property proportion proposal propose proposed prosecutor prospect protect protection protein
protest proud prove provide provider province provision psychological psychology public
publication publicly publish publisher pull punishment purchase pure purpose pursue push put
qualify quality quarter question quick quickly quiet quietly quit quite quote
race racial radical radio rail rain raise range rank rapid rapidly rare rarely rate rather rating
ratio raw reach react reaction read reader reading ready real reality realise realize really
reason reasonable recall receive recent recently recipe recognition recognise recognize
recommend recommendation record recording recover recovery recruit red reduce reduction refer
reference reflect reflection reform refugee refuse regard regarding regardless regime region
regional register regular regularly regulate regulation reinforce reject relate relation
relationship relative relatively relax release relevant relief religion religious rely remain
remaining remarkable remember remind remote remove repeat repeatedly replace reply report
reporter represent representation representative republic reputation request require requirement
research researcher resemble reservation resident resist resistance resolution resolve resort
resource respect respond respondent response responsibility responsible rest restaurant restore
restriction result retain retire retirement return reveal revenue review revolution rhythm rice
rich rid ride right ring rise risk river road rock role roll romantic roof room root rope rose
rough roughly round route routine row rub rule run running rural rush
sacred sad safe safety sake salad salary sale sales salt same sample sanction sand satellite
satisfaction satisfy sauce save saving say scale scandal scared scenario scene schedule scheme
scholar scholarship school science scientific scientist scope score scream screen script sea
search season seat second secret secretary section sector secure security see seed seek seem
segment seize select selection self sell senate senator send senior sense sensitive sentence
separate sequence series serious seriously serve service session set setting settle settlement
seven several severe shade shadow shake shall shape share sharp she sheet shelf shell shelter
shift shine ship shirt shock shoe shoot shooting shop shopping shore short shortly shot should
shoulder shout show shower shut sick side sigh sight sign signal significance significant
significantly silence silent silver similar similarly simple simply sin since sing singer single
sink sir sister sit site situation six size skill skin sky slave sleep slice slide slight
slightly slip slow slowly small smart smell smile smoke smooth snap snow so soccer social society
soft software soil solar soldier solid solution solve some somebody somehow someone something
sometimes somewhat somewhere son song soon sophisticated sorry sort soul sound soup source south
southern space speak speaker special specialist species specific specifically speech speed spend
spending spin spirit spiritual split spokesman sport spot spread spring square squeeze stability
stable staff stage stair stake stand standard standing star stare start state statement station
statistics status stay steady steal steel step stick still stir stock stomach stone stop storage
store storm story straight strange stranger strategic strategy stream street strength strengthen
stress stretch strike string strip stroke strong strongly structure struggle student studio
study stuff stupid style subject submit subsequent substance substantial succeed success
successful successfully such sudden suddenly sue suffer sufficient sugar suggest suggestion suit
summer summit sun super supply support supporter suppose supposed supreme sure surely surface
surgery surprise surprised surprising surprisingly surround survey survival survive survivor
suspect sustain swear sweep sweet swim swing switch symbol symptom system
table tactic tail take tale talent talk tall tank tap tape target task taste tax taxpayer tea
teach teacher teaching team tear technical technique technology teen teenager telephone
television tell temperature temporary ten tend tendency tennis tension tent term terms terrible
territory terror terrorism terrorist test testify testimony testing text than thank thanks that
the theatre theater their them theme themselves then theory therapy there therefore these they
thick thin thing think thinking third thirty this those though thought thousand threat threaten
three throat through throughout throw thus ticket tie tight time tiny tip tire tired tissue title
to tobacco today toe together toilet tomato tomorrow tone tongue tonight too tool tooth top topic
toss total totally touch tough tour tourist tournament toward towards tower town toy trace track
trade tradition traditional traffic tragedy trail train training transfer transform
transformation transition translate transport transportation travel treat treatment treaty tree
tremendous trend trial tribe trick trip troop trouble truck true truly trust truth try tube tunnel
turn twelve twenty twice twin two type typical typically
ugly ultimate ultimately unable uncle under undergo understand understanding unfortunately
uniform union unique unit unite united universal universe university unknown unless unlike
unlikely until unusual up upon upper urban urge us use used useful user usual usually utility
vacation valley valuable value variable variation variety various vary vast vegetable vehicle
venture version versus very vessel veteran via victim victory video view viewer village violate
violation violence violent virtually virtue virus visible vision visit visitor visual vital voice
volume volunteer vote voter vs vulnerable
wage wait wake walk wall wander want war warm warn warning wash waste watch water wave way we
weak wealth wealthy weapon wear weather wedding week weekend weekly weigh weight welcome welfare
well west western wet what whatever wheel when whenever where whereas whether which while whisper
white who whole whom whose why wide widely widespread wife wild will willing win wind window wine
wing winner winter wipe wire wisdom wise wish with withdraw within without witness woman wonder
wonderful wood wooden word work worker working works workshop world worried worry worth would
wound wrap write writer writing wrong
yard yeah year yell yellow yes yesterday yet yield you young youth zone
""", """
able absent abundant accelerate accepted accident accompanied accomplish accordingly accurately
achieved acquired actively adding adequately adjacent adjusted administer advanced adverse
affected affordable aged agreed aimed alert aligned allocate allowed alone alter altered amend
ample analyse anchor annually apparent applied approaching approved arising arranged assigned
assisted assured attached attempted attended avoided backed balanced banned based bearing beaten
beneficial binding blocked boosted borne bought bounded broken brought built burnt busy
calculated capped carried caught caused certified changed charged checked chosen claimed cleared
closed collected combined committed compared competing compiled completed concluded conducted
confirmed connected considered constrained contained continued controlled converted convinced
correctly covered created crossed cumulative cut damaged dated dealt declared declining
decreasing dedicated deemed defined delayed delivered demanding dependent depending deployed
designed desired detailed determined developed devoted directed disclosed discussed displaced
distinct divided documented doing done doubled downward drafted drawn driven dropped earned eased
effectively elected eligible emerging enabled ended engaged enhanced ensured entered entitled
equipped essential established estimated evaluated evident exceeding excess excluding exclusive
executed exempt existing expanded expected experienced expired explained exposed extended
extensive failed falling familiar favourable favorable featured filed filled financed finished
fitted fixed flagged flat flexible flowing focused followed forced formed forthcoming found freely
frozen fulfil fulfilled furnished gained generated given governed granted growing guaranteed
guided halted handled happened heavily held helped higher highest hired holding hosted housed
identified ignored implied imposed improved incurred indicated induced informed initiated
insured intended introduced invested invited involved issued joined judged kept known labelled
lagging largest lasting launched led lengthy levied limiting linked listed loaded located locked
lodged longer lowered lowest made maintained managed marked matched measured merged met missed
mixed modelled monitored moved named needed negotiated noted noticed observed obtained occupied
offered opened operated opposed ordered organised outlined owned paid partial passed pending
permitted placed planned pledged posted preferred prepared presented pressed prevailing priced
prior processed produced projected promised proposed protected proven provided published pulled
purchased pursued qualified raised ranked rated reached received recorded recovered reduced
referred reflected regarded registered regulated rejected related released relevant relied
remained removed renewed repaid replaced reported represented requested required reserved
resolved restricted resulting retained returned revealed reversed reviewed revised rising ruled
satisfied saved scheduled secured seen selected sent separated served settled shared shifted
shown signed simplified sized slowed sold solved sought specified spent split spread stable
started stated steady stopped strained stretched structured submitted subject succeeded suffered
suggested suited supplied supported surveyed suspended sustained taken targeted tested tied
tight timely tracked traded trained transferred treated triggered turned typical unchanged
uncertain underlying understood undertaken unpaid unused updated upgraded used valued varied
verified viewed visible voted waived weighted widened withdrawn won worked worse worst written
yearly
""", """
about above across after against along amid among around because before behind below beneath
beside besides between beyond despite during except inside into near onto outside over past per
plus since than through throughout till toward towards under unless unlike until unto upon via
versus whereas whether while within without
""") | _m.GENERAL

PLACES = _words("""
afghan africa african ajman alain albania algeria america american americas andhra anglo angola
arab arabia arabian argentina armenia asia asian assam atlantic australia australian austria
austrian azerbaijan bahrain bahraini baltic bangalore bangladesh bangladeshi barsha belgium
bengal bengali bengaluru bhopal bhutan bihar brazil brazilian britain british brunei bulgaria
burma cairo cambodia canada canadian caribbean chandigarh chennai chile china chinese cochin
coimbatore colombia colombo croatia cyprus czech dammam deira delhi denmark dhabi dhaka doha
dubai dutch egypt egyptian emirati emirates england english eritrea estonia ethiopia euro
eurasia eurozone europe european fiji finland france french fujairah german germany ghana goa
greece greek gujarat gujarati gulf gurgaon gurugram haryana himachal hindi hindu hong hungary
hyderabad iberia iberian iceland india indian indonesia indonesian indore iran iranian iraq
iraqi ireland irish israel istanbul italian italy jaipur jakarta japan japanese jebel jeddah
jharkhand jordan jordanian kanpur karachi karnataka kashmir kazakhstan kenya kerala khaleeji
kochi kolkata kong korea korean kuwait kuwaiti lahore lanka lankan latin lebanese
lebanon libya london lucknow ludhiana madhya madras maharashtra malaysia malaysian maldives
malta manama mauritius mexico mideast mumbai muscat myanmar nagpur nepal nepalese netherlands
nigeria nordic norway norwegian odisha oman omani orissa pacific pakistan pakistani palestine
persian peru philippine philippines poland polish portugal portuguese pradesh pune punjab
punjabi qatar qatari rajasthan riyadh romania russia russian rwanda saudi scandinavia
scandinavian scotland serbia sharjah shenzhen siam sikkim sindh singapore slovakia somalia spain
spanish sudan surat sweden swedish swiss switzerland syria tamil tanzania telangana thai thailand
tiruppur tokyo tunisia turkey turkish turkmenistan uae uganda uk ukraine us usa uttar uttarakhand
uzbekistan vietnam vietnamese yemen zambia zimbabwe ras umm qaiwain khaimah abu ain sri
ksa sohar duqm salalah dhofar nizwa jubail yanbu khobar jizan jazan rabigh ruwais
mussafah hamriyah morbi vapi dahej mundra jamnagar ankleshwar hosur pithampur bhiwandi tirupur
klang johor penang labuan selangor sarawak batam cikarang karawang bekasi surabaya rayong
chonburi
""") | _m.PLACES

# the abbreviations Indian and Gulf papers use inside company names ("Inds.",
# "Engg."; `NAME_ABBREVIATIONS` below), and those of roles and offices ("GM",
# "Secy."), which no name carries; both are part of `BUSINESS`
_NAME_ABBREVIATIONS = """
inds ind mfg mfrs mfr engg eng intl corpn corp mktg chem pharma trdg trdng gen const constn
tech elec bldrs devs dev fin inv invt mgmt assoc dist pdts prods prod sys svcs serv natl govt
cons contr co ltd pvt bros est exp imp ent agr agri tex txt hosp hosps plt
dept div grp hldgs hldg cos inc llc plc
"""
_ROLE_ABBREVIATIONS = """
ops admin acct accts sec secy jt ass asst gm agm dgm vp evp svp avp prop propr mgr dir chmn
retd rtd
"""

BUSINESS = PLACES | _words("""
acceptance accounting accounts accrual accruals accrued acquisition acquisitions actuals
adequacy adjustment administrative advances advisory affiliate affordability aged ageing aging
aggregate aggregator agreement allocation allotment allowance amalgamation amortisation
amortization annexure annuity antecedents appraisal appraised arbitrage arrears articles
assessee assets assignee assignment associates assurance attachment audit audited auditor
authorised authorized availed availment backlog bailout balancesheet bancassurance banker
banking bankruptcy bankable barometer basel basis bearer benchmark benchmarks beneficiary bid
bidder bidding billing bills bonds booking borrower borrowers borrowing borrowings bourse
breakeven breakup bridge broker brokerage buffer bullet buyback buyers bylaws callable capex
capitalisation capitalization capitalised capitalized cashflow cashflows ceiling certificate
certification cess chargeable charges cheque cheques circular clause clauses clearance clearing
closing collateral collaterals collections commodities commodity compliance compounding
concentration concessional conditions consideration consolidated consolidation consortium
contingencies contingency contingent contracting contractual conversion convertible
cooperative coupon covenant covenants creditor creditors creditworthiness crore crores custody
custodian customs cyclical cyclicality debenture debentures debit debtor debtors default
defaulter defaults deferral deferred deficit delinquency delinquent demerger denominated
deposits depreciation derivative derivatives devaluation diligence directors disbursal
disbursals disbursement disbursements disclosure disclosures discounting dissolution dividend
dividends documentation drawal drawdown drawdowns drawings dues duration ebitda encumbrance
encumbrances endorsement enhancement entities entity escalation escrow estimated estimates
exchequer exemption exit expenditure expenditures exports exposures facilities factoring filing
financials financier financiers financing fiscal fixed floating forex forecast forecasts
foreclosure forfaiting forward franchise freehold funded funds gearing gilt goodwill grace grants
gratuity guarantor guarantors haircut hedge hedged hedging holdco holdings hypothecated
hypothecation impairment imports indebtedness indemnity inflow inflows insolvency instalment
instalments installment installments instruments intangible intangibles interest inventories
inventory investee invoice invoiced invoices invoicing issuance issuer issuers lakh lakhs lac
lacs leasehold leasing ledger lender lenders lending leverage leveraged liabilities liability
lien limits liquidation liquidity listing loans lockup losses maturity merchant merger mergers
mezzanine moratorium mortgaged netting networth nominal nominee notional novation obligor obligors
offtake offtaker offtakers opco operating outflow outflows outstanding outstandings overdraft
overdue overdues overheads payable payables payback payout payouts penal pension perpetual
pledge pledged portfolio prepaid prepayment prepayments principal profitability projections
promissory promoter promoters proprietor proprietors proprietorship provisioning provisions
purchases quotation realisable realisation realization rebate receivable receivables reconciliation
redeemable redemption refinance refinancing reimbursement reinvestment remittance remittances
renewal rentals repayment repayments repo repricing rescheduling reserves restated
restructured restructuring retained revaluation revenues revolving riskier rollover royalty
sanctioned sanctions securitisation securitization securities secured seniority shareholder
shareholders shareholding shares sinking solvency sponsor sponsors spreads stakeholder
stakeholders standalone statutory stressed subordinated subordination subscriber subscription
subsidiaries subsidiary subsidies subsidy surety surplus syndicated syndication takeover
tangible tariff tariffs taxation tenor tenors tenure topco tranche tranches transaction
transactions treasury trustee trustees turnover unaudited underwriting unencumbered unhedged
unlisted unsecured upfront utilisation utilization valuation valuations variance vendor
vendors vintage volatility waiver waivers warrant warrants writeoff writeoffs yields
""", """
accountant actuary administrator adviser advisor advisors agent analyst appraiser architect
assessor associate auditor auditors authority board broker ceo cfo chair chairman chairperson
chairwoman chief clerk commissioner committee consultant consultants controller coo counsel
cto custodian dealer deputy designate director directors employee engineer engineers executive
executives founder founders guarantor head inspector investigator karta liquidator management
manager managers managing member members minister nominee officer officers official operator
owner partner partners president principal proprietor receiver registrar regulator
representative retd retired secretary signatory staff superintendent supervisor surveyor team
treasurer trustee valuer vice
""", """
act acts amendment approvals authorities bench bureau charter circulars code codes commission
compliance constitution court decree directive directives exemption filings framework gazette
guideline guidelines inspection judgment jurisdiction licence licences license licenses
licensing mandate mandatory ministry norm norms notification notifications ordinance permits
policy regulation regulations regulator regulators regulatory registration registry returns
rule rules schedule statute statutes statutory tribunal tribunals
""", """
aerospace agribusiness agriculture agrochemicals agro airline airlines airport airports alloy
alloys aluminium aluminum apparel apparels appliances aquaculture assembly auto autos automobile
automobiles automotive aviation ayurveda bakery bars battery beverage beverages billet billets
biscuit biscuits biotech boiler boilers bottling brewery brick bricks builders bulk cable cables
canning cargo carpet carpets casting castings catering cement cements ceramic ceramics chemical
chemicals chips clinker coal coating coatings coil coils coke commodity components composites
concrete confectionery construction consumables containers contractor contractors copper cosmetics
cotton crude cutlery dairy defence denim developer developers diesel distillery distributor
distributors drilling drill drills drugs dyeing dyes edible electrical electricals electronics
energy engineering equipment ethanol exporters export exporter fabrics fabrication farming
fertiliser fertilisers fertilizer fertilizers fibres fibers films finishing fisheries fittings
flour footwear forging forgings foundry freight fuels furnace furnaces gems generation generics
granite graphite grid gypsum handicrafts handloom hardware healthcare highways hosiery hospitality
hospitals hotels hydro hydrocarbon hydrocarbons importer importers impex industries infra
infrastructure ingot ingots irrigation jewellery jewelry jute kiln knitwear laboratories
leasing lighting lime limestone liquor logistics lubricants lumber machinery machines
manufacturing marble marine media metals mill milling mills mineral minerals mining motors
offshore oilfield packaging paints papers pesticides petrochemicals petroleum pharma
pharmaceutical pharmaceuticals pipes plantation plantations plants plastics plywood polymer
polymers ports poultry printing processing processors projects properties pulp pumps quarry
railway railways realty refinery refineries refining renewable renewables resin resins retail
retailer retailers rolling rubber scrap seafood semiconductor semiconductors shipping ships
shipbuilding shipyard silk smelter smelters software solvent solvents spices spinning spinners
sponge steels sugar supermarket supermarkets supplies surgical telecom telecommunications
terminal terminals textile textiles tiles timber tolls tourism towers toys tractor tractors
trader traders trading transmission trucking tubes turbine turbines tyre tyres utilities
vegetables warehouse warehouses warehousing weaving wheat wires wool yarn yarns zinc tmt
""", """
app apps cloud cyber dashboard erp excel fintech laptop mobile platform portal server servers
website internet intranet backup recovery outage
""", """
avenue bay beach boulevard canal cape capital city coast colony corridor creek delta district
emirate estate forest freezone harbour harbor highway hills island islands lake marina metro
mount nagar oasis park peninsula plaza port province region river road sector square state
street suburb taluka tehsil town township valley village ward zone north south east west
northern southern eastern western central middle far near upper lower greater mainland
overseas domestic foreign local regional national international global federal municipal
rural urban metropolitan coastal inland
""", """
hindu muslim islamic christian sikh jain buddhist parsi catholic sharia shariah halal
""", """
january february march april may june july august september october november december jan feb
mar apr jun jul aug sep sept oct nov dec monday tuesday wednesday thursday friday saturday
sunday quarter quarterly half annual annually fiscal ytd mtd ttm ltm est estd estimated act
actual proj projected prov provisional bud budgeted aud unaud
""", _NAME_ABBREVIATIONS, _ROLE_ABBREVIATIONS, """
undivided cooperative co-operative mutual registered charitable nonprofit non-profit
welfare educational religious public private limited joint stock sole one apex nodal
listed unlisted
""", """
administration advisory agency arrangement assessment benchmark branch brand cluster committee
competitor competitors concern consultant consumer dealer distribution division enterprise
establishment facility factory firm firms franchise headquarters institution institutions
investor network office operations order orders organisation organization outlet outlets
ownership partnership performance portfolio practice premises production profile promoter
proprietor purchase quality report research resources revenue scheme segment shareholder
stakeholder standard strategy structure subsidiary supplier supply territory tender trade
trader unit vendor venture volume workforce background overview summary outlook prospects
strengths strength weaknesses weakness opportunities threats swot pestle highlights observations
observation comments remarks conclusion recommendation rationale justification proposal
deviation deviations exception exceptions waiver conditions covenant terms pricing collateral
limits exposure utilisation utilization conduct behaviour behavior history track record
experience governance succession lineage pedigree reputation standing integrity character
capability competence qualification qualifications composition constitution incorporation
clearances litigation disputes dispute claims commitments arrangements agreements pipeline
visibility diversification diversified geography mix footprint presence reach penetration
positioning competitiveness moat barriers entry consolidation fragmentation fragmented
fragment integrated integration mitigant mitigants mitigation mobilisation mobilization
occupancy seasonality seasonal spectrum tier tiers unbilled unsold zero safeguard levies levy
liquid discharge effluent diagnostic diagnostics expo reverse sanctioning appraising
underwriter originator origination servicing servicer recoveries resolution restructure
rehabilitation revival turnaround insolvent viability viable feasibility sustainability
sustainable concentrated unleveraged rated unrated regulated unregulated organised organized
unorganised unorganized formal informal oriented intensive variable noncurrent term short
long medium greenfield brownfield expansion modernisation modernization debottlenecking
commissioning commissioned implementation execution delays delay overrun overruns slippage
milestone milestones completion handover possession sanction disbursement drawdown repayment
schedule moratorium tenor tenure door coverage cover multiple multiples ratio ratios
benchmarking peer peers comparables comparable median quartile average averages trend trends
cycle cycles cyclical downturn upturn slowdown recovery recession boom bust inflationary
deflationary hike hikes cut cuts easing tightening monetary fiscal policy policies scheme
schemes subsidy incentive incentives duty duties tariff levy cess surcharge rebate drawback
refund refunds input credit reversal reversals assessment assessments scrutiny notice notices
demand demands appeal appeals tribunal penalty penalties prosecution default defaults
overdue overdues delinquency stress stressed special mention watchlist watch list early
warning signals signal triggers trigger red flag flags alert alerts monitoring review reviews
renewal renewals enhancement enhancements reduction reductions takeover takeovers buyout
buyouts acquisition acquisitions divestment divestments disinvestment privatisation
privatization nationalisation listing delisting merger demerger amalgamation arrangement
scheme spin hive slump sale transfer assignment novation substitution release discharge
satisfaction closure foreclosure prepayment preclosure part payment instalment installment
bullet balloon ballooning amortising amortizing step up step down sculpted sculpting door
tranche tranches sub limit sublimit sublimits interchangeability interchangeable fungible
fungibility ceiling cap caps floor floors collar collars band bands corridor reset resets
spread spreads margin margins markup premium discount concession concessions waiver waivers
relaxation relaxations dispensation exemption exemptions deferment deferments extension
extensions holiday holidays standstill forbearance compromise settlement settlements one time
haircut haircuts sacrifice sacrifices write write-off write-offs writeback provision
provisions provisioning coverage cushion buffer buffers headroom slack ample adequate
inadequate sufficient insufficient shortfall shortfalls gap gaps mismatch mismatches excess
surplus deficit deficits negative positive neutral stable outlook watch upgrade upgrades
downgrade downgrades affirmation affirmed placed withdrawn suspended reinstated assigned
""", """
is are was were been being am has had does did doing having cannot whom whose whoever
whichever wherever hence thus thereby therein thereof hereby herein whereby nor yet either
neither several various certain same another else rather quite very too also only just even
still already soon later earlier often seldom rarely usually generally typically normally
mostly largely mainly chiefly broadly roughly nearly almost about around approximately exactly
precisely strictly fully partly partially wholly entirely completely totally altogether
""", """
medical clinical dental nursing pharmacy pharmacies clinic clinics hospital health wellness
care research institute institution university college school academy campus centre center
club association federation council chamber authority bureau agency ministry department court
mosque temple church cathedral palace museum stadium arena hall gardens garden villa villas
residence residences apartments apartment heights plaza mall market souk bazaar hub tower
towers complex building buildings city township industrial logistics free trade technology
science knowledge media healthcare education educational sports tourism heritage cultural
financial business commercial residential retail hospitality airport seaport dryport
""", """
bharat kisan ayushman jan dhan pradhan mantri yojana mission abhiyan nidhi samriddhi swachh
digital startup standup make skill smart amrut awas gramin shahari udyam udyog vyapar
""", """
model models modelling modeling note notes noting site sites cost costs costing price prices
pricing fee fees tax taxes plan plans planning plant power service services report reports
reporting form forms filing quarter quarters bar bars rod rods plate plates sheet sheets pipe
tube coil wire ingot rebar rebars beam beams channel channels angle angles pig sponge scrap
melt melting casting mould forming rolling drawing coating
""", """
broking broker brokers brokerage dormant conglomerate defunct inactive liquidated bankrupt
struck amalgamated distressed rescued revived syndicate cartel monopoly duopoly oligopoly
benevolent microfinance chit provident superannuation insurer reinsurer actuarial
dealership wholesaler wholesale franchisor franchisee licensee licensor concessionaire stockist
processor dredging exploration upstream midstream downstream discom genco transco tolling hybrid
refurbishment insurtech proptech edtech healthtech agritech regtech unicorn incubator accelerator
vertically horizontally nearshoring laminates sanitaryware cocoa cashew shrimp hatchery pesticide
agrochemical tubewell borewell sugarcane ginning knitting garmenting tannery handicraft rugs
fixtures fasteners valves compressors generators switchgear conductors inverters thermal biomass
biofuel winery snacks noodles pasta oilseeds vanaspati ghee icecream chilled courier parcel
haulage bunkering stevedoring dockyard tramway expressways dams broadband cinema multiplex casino
lottery fragrances toiletries detergents hygiene diapers biosimilars vaccines chemists druggists
implants orthopaedic ophthalmic optical eyewear diamonds bullion platinum luxury polyester nylon
viscose acrylic spandex filament staple specialty pigments adhesives sealants cartons corrugated
ferrous nonferrous titanium magnesium stampings extrusions readymix insulation rental manpower
analytics horticulture floriculture sericulture apiculture forestry lignite ore bauxite gravel
desalination sewage sanitation motorcycles scooters ancillaries showrooms durables handsets
datacentre datacenter saas ecommerce marketplace quickcommerce hypermarket convenience kiosks
vending depository wallets moneychanger jeweller precious induction generic
hydel turnkey conveyor hvac surveillance rooftop braking customised customized disruptive inbound
secondary tertiary quaternary preventive snack ayurvedic herbal unani homeopathic dye ferro nickel
woven nonwoven knitted powerloom khadi synthetic blended readymade innerwear outerwear stainless
galvanised galvanized structural ductile precision bio stepper traction merchandise basmati gem
garment diamond allied auxiliary ancillary speciality refractory abrasive tile sanitary fastener
pump valve compressor inverter lithium module metallurgical spice logistic salvage wheeler
takaful wakala mudaraba modaraba musharaka waqf sukuk ijarah tawarruq murabaha istisna qard
bumiputera hawala kirana dal khandsari beedi sahakari gaushala mandi arhtiya
""") | _m.BUSINESS

ACRONYMS = _words("""
AED USD EUR GBP SAR QAR KWD BHD OMR INR JPY CNY CHF EGP PKR SGD AUD CAD HKD NZD ZAR LKR BDT NPR
MYR IDR THB KRW TRY RUB BRL MXN NGN KES JOD IQD MAD SEK NOK DKK PLN
DSCR EBITDA EBIT EBT PBT PAT PBDIT PBIT NPAT OPM NPM GPM TOL TNW ATNW NW NWC WC WCL CC OD LC
LCS BG BGS SBLC TL TLS FB NFB MPBF DP NPA NPAS NPL NPLS SMA ECL IFRS GAAP IND AS CAGR YOY QOQ
ROE ROCE ROA RONW ROI EPS DPS BVPS PE EV LTV DSRA DSR MRA TRA KYC AML CFT PEP PEPS UBO GST VAT
TDS TCS PAN CIN DIN LLPIN GSTIN MSME MSMES SME SMES MSE PSU PSUS PSB PSBS CPSE SEZ EOU FDI FPI
FII ECB ECBS NRI OCI RBI SEBI IRDAI IRDA NHB NABARD SIDBI EXIM ECGC CGTMSE MUDRA CIBIL CRISIL
ICRA CARE FITCH BBB AAA AA BB CCC NCLT NCLAT IBC DRT SARFAESI RERA MCA ROC CBUAE SAMA QCB CBB
CBK CBO DFSA FSRA ADGM DIFC DMCC JAFZA RAKEZ SAIF KIZAD CMA ADX DFM NSE BSE MCX LME OPEC EPC
OEM OEMS PPA PPAS PPP BOT BOO BOOT HAM TOT DBFOT IPP IPPS DISCOM DISCOMS GENCO TRANSCO CGD LNG
LPG CNG PNG PNGRB CERC SERC NTPC REC PFC IREDA SECI UDAY RPO EPCG DGFT FOB CIF CFR DDP EXW LCL
FCL TEU TEUS DWT GRT MT MMT MTPA TPA TPD TPH MW GW KW MWH KWH GWH BPD MMBTU MMSCMD SCM CBM SQFT
SFT KM KMS NOS PCS API APIS KSM CDMO CRO CRAMS USFDA FDA WHO GMP EU UK US USA UAE GCC MENA APAC
EMEA SAARC ASEAN BRICS IMF WTO OECD CPI WPI GDP GVA IIP PMI MPC CRR SLR LAF MSF NDTL CASA NIM
NII CAR CRAR CET LCR NSFR HQLA ALM IRRBB VAR ICAAP KPI KPIS MIS ERP SAP CRM CEO CFO COO CTO MD
ED CS CA CFA KMP HR IT IP QA QC HSE ESG CSR SDG ESOP ESOPS IPO FPO QIP OFS NCD NCDS CP CPS CD
CDS FCCB GDR ADR CCPS OCPS CCD OCD NCRPS INVIT INVITS REIT REITS AIF AIFS PMS AMC AMCS MF MFS
NAV AUM SIP ETF NBFC NBFCS HFC HFCS MFI MFIS SFB SFBS ARC ARCS CIC CICS PSL PSLC ECLGS PLI PMAY
SPV SPVS JV JVS LLP LLPS OPC HUF FMCG QSR HORECA SKU SKUS TMT HRC CRC CRNO CRGO GP GC SS MS DRI
BF EAF IF SMS PVC HDPE LDPE PET PP BOPP BOPET PPC PSC RMC AAC ICT IOT AI ML SAAS TAT SLA SLAS NOC
NOCS MOU MOA AOA LOI LOA LOU BL AWB ICD CFS DPD NPI CMS FX FY CY YTD MTD TTM LTM Q1 Q2 Q3 Q4 H1
H2 IRR NPV WACC DCF FCF FCFE FCFF CFO CFI CFF PPE CWIP ROW EMI EMIS BPS LTRO RWA RWAS PD LGD EAD
ICR ISCR FACR TIR DER OCF CBR CRR NBFI DFI DFIS MDB MDBS IFC ADB AIIB WB EBRD EIB JBIC JICA
KFW SACE ECA ECAS SINOSURE NEXI HERMES ISO BIS IEC BEE CPCB SPCB EIA EC CRZ RBI NHAI MORTH
NHPC SJVN BHEL BPCL HPCL IOCL ONGC GAIL SAIL NMDC CIL MOEF MNRE CEA DCF ATC AT&C CUF PLF PPA
SEB SEBS SLDC NLDC RLDC IEX PXIL GNA LTA MTOA STOA HT LT EHV UHV GIS AIS DMS SCADA ARR ACS
SPA SPAS APS
""") | _m.ACRONYMS

# A full stop after one of these is no sentence's end, though the line ends
# there: "Contoso Engg." then "Works Ltd" on the next line is one name; so
# are "St.", "Mt." and "Ft." ("Northwind St. Louis Holdings").
NAME_ABBREVIATIONS = _words(_NAME_ABBREVIATIONS, "st mt ft")

# Read from market_words.py (see its docstring), with the words the screen's own
# rules name: a place of several words is one place ("Jebel Ali Contoso FZE"
# teaches "Contoso"), and a legal form after only institutions, descriptors and
# places names a kind of company ("an ADGM Ltd company", "a Mainland LLC"); so
# does one after an acronym for a kind of company ("an SPV LLC", "a PSU Ltd").
PLACE_PHRASES = _m.PLACE_PHRASES | _phrases("""
jebel ali
ras al khaimah
umm al quwain
abu dhabi
al ain
kuala lumpur
johor bahru
port klang
navi mumbai
new delhi
tamil nadu
west bengal
uttar pradesh
madhya pradesh
andhra pradesh
himachal pradesh
hong kong
sri lanka
saudi arabia
united arab emirates
ras laffan
khalifa port
hamad port
""")
INSTITUTIONS = _m.INSTITUTIONS | _words("""
adgm difc dmcc jafza dafza rakez saif kizad dso dic dhcc sgx nse bse bursa idx tadawul adx dfm
msx qse boursa nasdaq nyse lse hkex szse jpx krx twse psx dse cse sebi rbi irdai cbuae sama qcb
cbb cbk cbo dfsa fsra bnm mas ojk bsp sbp cbsl bddk spk
""")
DESCRIPTORS = _m.DESCRIPTORS | _words("""
mainland onshore offshore free zone professional civil trading general dormant shelf orphan
nominee listed unlisted private public exempt branch representative prescribed restricted
foreign local domestic resident non-resident licensed licenced regulated unregulated registered
unregistered incorporated unincorporated protected segregated cell single-owner single-member
one-person sole-owner wholly-owned state-owned government-owned family-owned closely-held
publicly-listed privately-held special-purpose
spv jv wos psu nbfc sme msme opc mnc gre soc soe
""")
