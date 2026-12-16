"""More everyday vocabulary for the screen, by market: places, institutions,
legal-structure descriptors and the finance and sector words of the bank's
markets (India, the Gulf, South and South-East Asia, Turkey, and the places
their trade runs through).

`common_words.py` joins each set here into its own list of the same kind, so
the screen (`screen.py`) reads them only through `common_words.py`:

- `PLACES`: one-word places (states, provinces, emirates, cities, industrial
  hubs, ports, free zones and regions) and their adjectives. A place word is
  never a name's distinctive word, and never learnt as a name on its own.
- `PLACE_PHRASES`: places of more than one word ("jebel ali", "kuala
  lumpur"), each as one lower-case string with single spaces.
- `INSTITUTIONS`: regulators, central banks, exchanges, free-zone
  authorities, courts and multilateral lenders, by their words or
  abbreviations, in lower case. None of them is a borrower's name.
- `DESCRIPTORS`: words that describe a kind of legal structure rather than
  name one ("mainland", "offshore", "dormant"). A legal form after nothing but
  these, articles and places is a kind of company ("a Mainland LLC").
- `BUSINESS`: finance, regulatory, accounting and sector words of these
  markets that are no names ("takaful", "kirana").
- `GENERAL`: other everyday words.
- `ACRONYMS`: finance, sector and regulator acronyms, in capitals, never
  learnt as a name.

Every list was written for this platform from general knowledge; nothing was
downloaded. No list holds the name of a company, a brand or a person: a word
here makes the screen keep a phrase, so a borrower's name must never be one.
All words are lower case except `ACRONYMS`.

The words are those an English credit guide for these markets uses, local
terms of art included ("kharif", "sukuk", "godown"). A place, a currency or a
crop that is also a common personal name is left out ("Salem", "Hassan",
"Anand", "Medina"), or, where guidance needs the word, kept in `GENERAL` only,
which the screen does not count against a person's name ("ramadan", "paddy",
"sabah"); so is a word the screen's endings would stretch to a surname ("dal"
also covers "Dalal"). The words Indonesian and Malay companies put in their
names ("jaya", "abadi", "nusantara", "sentosa") are left out, because "PT"
makes a name only of two words that are no everyday word. The acronyms are
the established ones of the markets' regulators and products, not every three
letters a borrower's initials might make, since an acronym here is never
learnt as a name.
"""
from __future__ import annotations


def _words(*blocks: str) -> frozenset[str]:
    return frozenset(w for block in blocks for w in block.split())


def _phrases(*blocks: str) -> frozenset[str]:
    return frozenset(" ".join(line.split()) for block in blocks
                     for line in block.splitlines() if line.strip())


PLACES: frozenset[str] = _words(
    # India: states, union territories and their old names
    """
arunachal chhattisgarh chattisgarh manipur meghalaya mizoram nagaland nadu tripura uttaranchal
andaman andamans nicobar dadra haveli daman diu jammu ladakh lakshadweep puducherry pondicherry
""",
    # India: regions and their adjectives
    """
konkan malabar deccan vidarbha marathwada saurashtra kathiawar khandesh kutch kachchh
bundelkhand purvanchal rayalaseema awadh malwa mewat terai doaba sundarbans sunderbans himalaya
himalayas himalayan gangetic marathi kannada kannadiga telugu malayalam malayali odia oriya
assamese konkani goan keralite kashmiri rajasthani haryanvi sindhi
""",
    # India: Maharashtra
    """
bombay thane poona nashik nasik aurangabad kolhapur solapur sangli satara amravati akola jalgaon
dhule latur nanded chandrapur bhiwandi ichalkaranji malegaon tarapur taloja chakan ranjangaon
talegaon pimpri chinchwad hinjewadi raigad ratnagiri sindhudurg alibag panvel uran dombivli
vasai virar palghar boisar khopoli lonavala baramati ahmednagar jalna parbhani wardha yavatmal
gondia bhandara
""",
    # India: the national capital region, Haryana, Uttar Pradesh and Uttarakhand
    """
noida ghaziabad faridabad manesar bawal rewari rohtak hisar hissar karnal ambala yamunanagar
kurukshetra bahadurgarh jhajjar panipat sonipat narela okhla bawana agra varanasi banaras
benares allahabad prayagraj meerut aligarh moradabad bareilly gorakhpur jhansi mathura vrindavan
firozabad saharanpur muzaffarnagar bhadohi mirzapur ayodhya faizabad etawah unnao hapur
bulandshahr shahjahanpur rampur sitapur hardoi sultanpur azamgarh ballia deoria basti gonda
bahraich lakhimpur pilibhit badaun budaun kannauj jaunpur ghazipur sonbhadra renukoot dadri
jewar khurja sikandrabad dehradun haridwar rudrapur roorkee haldwani kashipur pantnagar
sitarganj kotdwar selaqui nainital almora
""",
    # India: Himachal Pradesh, Jammu and Kashmir, Ladakh and Punjab
    """
shimla baddi solan nalagarh parwanoo kangra kullu manali dharamshala hamirpur sirmaur srinagar
leh kargil kathua udhampur anantnag baramulla sopore kupwara katra amritsar jalandhar patiala
bathinda mohali gobindgarh phagwara hoshiarpur moga rajpura pathankot ferozepur firozpur
kapurthala sangrur barnala zirakpur malerkotla batala muktsar abohar fazilka nawanshahr ropar
rupnagar nangal
""",
    # India: Rajasthan and Gujarat
    """
jodhpur udaipur kota ajmer bikaner bhilwara alwar bhiwadi neemrana kishangarh makrana
chittorgarh chittor pali barmer jaisalmer sikar jhunjhunu nagaur sriganganagar ganganagar beawar
banswara dungarpur bharatpur dholpur karauli tonk bundi jhalawar kotputli behror sojat balotra
rajsamand nathdwara ahmedabad vadodara baroda rajkot bhavnagar jamnagar junagadh gandhinagar
bharuch ankleshwar dahej vapi valsad navsari morbi mundra kandla hazira pipavav alang sanand
halol mehsana gandhidham bhuj porbandar veraval dholera kalol nadiad palanpur himmatnagar
surendranagar amreli botad okha jetpur wankaner thangadh unjha sidhpur bardoli vyara jhagadia
pandesara udhna sarigam umbergaon magdalla navlakhi jafrabad mandvi anjar bhachau kadi chhatral
savli waghodia
""",
    # India: Madhya Pradesh, Chhattisgarh, Jharkhand and Bihar
    """
gwalior jabalpur ujjain dewas pithampur mandideep ratlam satna rewa katni singrauli chhindwara
itarsi hoshangabad narmadapuram shivpuri bhind khargone khandwa burhanpur neemuch mandsaur
shajapur maihar damoh malanpur banmore raipur bhilai durg bilaspur korba raigarh rajnandgaon
jagdalpur ambikapur dantewada bastar urla siltara ranchi jamshedpur dhanbad bokaro hazaribagh
deoghar giridih ramgarh adityapur jharia chaibasa pakur dumka godda patna muzaffarpur
bhagalpur darbhanga purnia begusarai barauni hajipur bettiah motihari saharsa katihar siwan
chapra arrah buxar sasaram nalanda rajgir bihta
""",
    # India: West Bengal, Odisha and the north-east
    """
calcutta howrah hooghly hugli asansol durgapur haldia kharagpur siliguri darjeeling malda
raniganj jalpaiguri bardhaman burdwan bankura purulia midnapore medinipur rajarhat barasat
bolpur krishnanagar berhampore baharampur alipurduar dankuni uluberia titagarh bhubaneswar
cuttack rourkela jharsuguda angul kalinganagar paradip paradeep dhamra gopalpur sambalpur
berhampur brahmapur balasore keonjhar sundargarh jajpur talcher damanjodi koraput rayagada
lanjigarh dhenkanal konark bargarh jagatsinghpur kendrapara guwahati dibrugarh jorhat silchar
tinsukia digboi numaligarh tezpur nagaon shillong agartala aizawl imphal kohima dimapur itanagar
gangtok bongaigaon duliajan sivasagar golaghat karimganj dhubri goalpara barpeta nalbari
byrnihat namchi pasighat tawang moreh dawki
""",
    # India: Andhra Pradesh, Telangana and Karnataka
    """
visakhapatnam vizag vijayawada guntur nellore tirupati kurnool kakinada rajahmundry
rajamahendravaram anantapur anantapuramu kadapa krishnapatnam gangavaram ongole eluru srikakulam
vizianagaram machilipatnam bhimavaram amaravati chittoor hindupur nandyal proddatur secunderabad
warangal karimnagar nizamabad khammam nalgonda mahbubnagar ramagundam kothagudem medak
sangareddy patancheru shamshabad zaheerabad mancherial adilabad siddipet mysuru mysore mangaluru
mangalore hubballi hubli dharwad belagavi belgaum kalaburagi gulbarga ballari bellary davanagere
shivamogga shimoga tumakuru tumkur mandya udupi hospet hosapete bidar raichur kolar chikmagalur
chikkamagaluru kodagu coorg karwar bagalkot bijapur vijayapura gadag haveri chitradurga
chamarajanagar ramanagara doddaballapur nelamangala hosakote bidadi narasapura peenya jigani
attibele anekal sandur koppal yadgir
""",
    # India: Tamil Nadu, Kerala, Goa and the other territories
    """
madurai tiruchirappalli trichy erode karur namakkal sivakasi thoothukudi tuticorin tirunelveli
vellore kanchipuram sriperumbudur oragadam ranipet ambur vaniyambadi dindigul thanjavur
nagapattinam cuddalore kumbakonam kanyakumari nilgiris ooty pollachi rajapalayam virudhunagar
hosur krishnagiri dharmapuri ennore kattupalli chengalpattu tiruvallur gummidipoondi ambattur
guindy tambaram avadi mettur neyveli tiruvannamalai villupuram karaikudi sivaganga
ramanathapuram pudukkottai theni kangeyam palladam somanur udumalpet mettupalayam coonoor
thiruvananthapuram trivandrum kozhikode calicut thrissur kollam quilon kannur alappuzha alleppey
palakkad malappuram kottayam idukki wayanad ernakulam kasaragod pathanamthitta vizhinjam munnar
kakkanad aluva angamaly kalamassery perumbavoor tirur ponnani vadakara thalassery guruvayur
kayamkulam panaji panjim margao madgaon mormugao ponda mapusa kundaim silvassa karaikal
""",
    # Pakistan
    """
balochistan baluchistan khyber pakhtunkhwa gilgit baltistan islamabad rawalpindi faisalabad
multan peshawar quetta sialkot gujranwala sukkur larkana bahawalpur sargodha sheikhupura kasur
okara jhang gujrat mardan gwadar thar tharparkar kotri hattar gadoon swat chitral mirpur
muzaffarabad sahiwal jhelum chakwal attock taxila nowshera kohat bannu khanewal vehari lodhran
pakpattan kamoke muridke hafizabad narowal daska wazirabad kharian chiniot jaranwala gojra
mianwali bhakkar layyah rajanpur turbat khuzdar zhob torkham wagah lasbela nawabshah dadu
shikarpur khairpur ghotki mirpurkhas thatta badin jamshoro sanghar korangi landhi pashtun
pakhtun saraiki pothohar potohar
""",
    # Bangladesh
    """
chittagong chattogram khulna rajshahi sylhet barisal barishal rangpur mymensingh comilla cumilla
narayanganj gazipur savar ashulia tongi mongla payra bogra bogura jessore jashore narsingdi feni
noakhali matarbari rooppur mirsarai tangail pabna kushtia dinajpur faridpur keraniganj sirajganj
brahmanbaria chandpur lakshmipur habiganj moulvibazar sunamganj kishoreganj netrokona jamalpur
sherpur manikganj munshiganj shariatpur madaripur gopalganj satkhira bagerhat jhenaidah magura
narail chuadanga meherpur natore naogaon joypurhat gaibandha kurigram lalmonirhat nilphamari
thakurgaon panchagarh patuakhali barguna pirojpur jhalokati bandarban rangamati khagrachari
teknaf sitakunda bhaluka rupganj sonargaon teesta tista buriganga bangla
""",
    # Sri Lanka, Nepal, Bhutan, the Maldives and Afghanistan
    """
kandy galle jaffna negombo trincomalee hambantota batticaloa kurunegala anuradhapura ratnapura
matara kalutara gampaha katunayake biyagama koggala badulla vavuniya mannar puttalam kegalle
polonnaruwa ampara matale monaragala kilinochchi mullaitivu horana panadura moratuwa dehiwala
kelaniya wattala seeduwa mirigama avissawella embilipitiya dambulla sigiriya bandarawela sinhala
sinhalese ceylon kathmandu pokhara lalitpur patan bhaktapur biratnagar birgunj bhairahawa butwal
dharan hetauda janakpur nepalgunj dhangadhi chitwan tarai madhesh koshi gandaki bagmati lumbini
karnali sudurpashchim itahari simara birtamod kakarbhitta kakarvitta tatopani nepali thimphu
phuentsholing phuntsholing paro bhutanese maldivian kabul kandahar herat jalalabad
""",
    # The UAE
    """
quwain jumeirah jumeira karama satwa qusais mirdif nahda jaddaf quoz warsan hatta dibba kalba
khorfakkan hamriyah sajaa mussafah musaffah mussaffah ruwais taweelah liwa dhafra habshan suqeim
jabal wadi khor souq sanaiya sanaiyah madinat rak uaq
""",
    # Saudi Arabia
    """
makkah mecca madinah asir tabuk jazan jizan najran bahah jouf khobar dhahran jubail yanbu
buraidah buraydah unaizah unayzah hofuf ahsa hasa qatif rabigh sudair kharj sakaka
arar khafji hejaz hijaz najd alula
""",
    # Qatar, Kuwait, Bahrain and Oman
    """
lusail mesaieed dukhan wakrah shuwaikh shuaiba shuaibah jahra farwaniya farwaniyah hawalli
salmiya fahaheel wafra zour sulaibiya muharraq riffa sitra hidd seef juffair awali salalah sohar
suhar duqm sur nizwa ibri ibra rustaq barka seeb khasab musandam dhofar batinah dhahirah wusta
sharqiyah sharqiya buraimi dakhiliyah rusayl ruwi qurum raysut shinas saham khaboura mirbat
""",
    # Iraq and Iran
    """
baghdad basra erbil mosul kirkuk karbala sulaymaniyah duhok nineveh diyala babil
nasiriyah kurdish kurdistan tehran isfahan esfahan mashhad tabriz ahvaz ahwaz qom karaj yazd
rasht kermanshah hamadan arak ardabil zahedan bushehr chabahar asaluyeh assaluyeh qeshm
khorramshahr abadan mahshahr gilan mazandaran khuzestan khorasan fars sistan baluchestan semnan
zanjan qazvin urmia sanandaj kerman sirjan anzali farsi
""",
    # Jordan, Lebanon, Syria, Palestine, Israel and Egypt
    """
amman irbid aqaba mafraq karak madaba jerash ajloun tafilah beirut tripoli sidon byblos
jbeil zahle bekaa jounieh baabda batroun nabatieh damascus aleppo homs latakia tartus syrian
palestinian gaza ramallah jerusalem eilat israeli nablus hebron jericho alexandria giza
suez ismailia luxor aswan hurghada damietta mansoura tanta zagazig asyut assiut minya
fayoum faiyum sokhna sinai alamein qena matrouh dakahlia sharqia gharbia monufia beheira
qalyubia safaga obour damanhour mahalla banha benha shubra helwan maadi heliopolis nile
""",
    # Turkey, in English letters and in Turkish ones
    """
ankara izmir i̇zmir bursa antalya adana konya gaziantep antep kayseri mersin kocaeli izmit
i̇zmit gebze denizli manisa eskisehir eskişehir sakarya adapazari adapazarı tekirdag tekirdağ
corlu çorlu trabzon samsun diyarbakir diyarbakır malatya hatay iskenderun i̇skenderun
kahramanmaras kahramanmaraş maras erzurum sivas balikesir balıkesir mugla muğla bodrum edirne
zonguldak karabuk karabük eregli ereğli aliaga aliağa dilovasi dilovası tuzla ambarli ambarlı
usak uşak afyon afyonkarahisar kutahya kütahya bolu duzce düzce ordu rize giresun artvin mardin
sanliurfa şanlıurfa urfa elazig elazığ tokat amasya corum çorum yozgat nevsehir nevşehir aksaray
nigde niğde kirsehir kırşehir kirikkale kırıkkale cankiri çankırı kastamonu sinop bartin bartın
bilecik yalova canakkale çanakkale kirklareli kırklareli isparta burdur osmaniye kilis adiyaman
adıyaman siirt sirnak şırnak hakkari bitlis ağrı kars ardahan igdir ığdır iğdır bayburt
gumushane gümüşhane erzincan tunceli bingol bingöl inegol i̇negöl cerkezkoy çerkezköy manavgat
alanya fethiye marmaris kusadasi kuşadası cesme çeşme torbali torbalı kemalpasa kemalpaşa gemlik
derince tarsus dortyol dörtyol yumurtalik yumurtalık payas filyos candarli çandarlı anatolia
anatolian thrace thracian marmara aegean cappadocia bosphorus bosporus dardanelles turkiye
türkiye
""",
    # The Levant, the Gulf and North Africa as regions
    """
levant levantine maghreb maghrib arabic hormuz socotra aden sanaa hodeidah mukalla hadramout
hadhramaut yemeni
""",
    # Malaysia
    """
johor kedah kelantan melaka malacca pahang penang perak perlis sarawak selangor terengganu
labuan putrajaya cyberjaya ipoh kuching seremban klang kuantan miri sibu bintulu sandakan tawau
kulim prai perai nilai rawang senai gebeng kemaman kerteh lumut taiping muar kluang segamat
bangi kajang subang puchong sepang cheras ampang gombak malay melayu sabahan sarawakian
""",
    # Singapore and Brunei
    """
singaporean jurong tuas changi tampines seletar punggol kallang bedok bishan loyang kranji
bruneian
""",
    # Indonesia
    """
aceh bali banten bengkulu gorontalo jambi jawa java javanese kalimantan borneo bornean lampung
maluku moluccas papua papuan riau sulawesi celebes sumatra sumatera sumatran yogyakarta jogja
jogjakarta surabaya bandung medan semarang makassar palembang batam balikpapan pekanbaru
denpasar malang bogor bekasi tangerang depok cikarang karawang cilegon samarinda pontianak
banjarmasin manado padang jayapura sorong kupang mataram cirebon tasikmalaya surakarta
purwakarta gresik sidoarjo pasuruan kudus jepara dumai bintan morowali halmahera belawan cilacap
merak bontang sumbawa lombok ambon ternate jabodetabek balinese
""",
    # Thailand, Vietnam, Cambodia, Laos and Myanmar
    """
chonburi rayong phuket pattaya ayutthaya nonthaburi chachoengsao songkhla krabi saraburi
prachinburi lamphun korat isan isaan lampang phitsanulok sriracha hanoi saigon haiphong danang
mekong sihanoukville battambang cambodian vientiane laotian yangon rangoon mandalay naypyidaw
thilawa kyaukphyu dawei burmese khmer
""",
    # The Philippines
    """
manila luzon visayas mindanao cebu davao makati taguig pasig batangas cavite bulacan pampanga
subic iloilo bacolod zamboanga mandaue mactan palawan bicol ilocos pangasinan tarlac bataan
leyte negros panay bohol mindoro calabarzon filipino
""",
    # China, Hong Kong, Macau and Taiwan
    """
macau macao taiwan taiwanese beijing shanghai guangzhou tianjin chongqing chengdu wuhan hangzhou
nanjing xiamen ningbo qingdao dalian suzhou wuxi dongguan foshan zhuhai shantou fuzhou quanzhou
hefei changsha zhengzhou jinan shenyang harbin changchun kunming nanning guiyang lanzhou urumqi
lhasa haikou yiwu wenzhou shaoxing jiaxing changzhou nantong yantai weihai tangshan handan
baotou taiyuan shijiazhuang hohhot ordos yinchuan xining zhanjiang lianyungang rizhao
qinhuangdao yangshan kowloon lantau taipei kaohsiung taichung hsinchu tainan keelung taoyuan
guangdong fujian zhejiang jiangsu shandong hebei henan hubei hunan jiangxi anhui shanxi shaanxi
sichuan yunnan guizhou guangxi hainan liaoning jilin heilongjiang gansu qinghai ningxia xinjiang
tibet tibetan yangtze bohai cantonese mandarin hokkien macanese uyghur uighur
""",
    # Japan and Korea
    """
osaka yokohama nagoya kobe kyoto fukuoka sendai hiroshima saitama kitakyushu niigata shizuoka
hamamatsu kumamoto kagoshima okinawa nagasaki hokkaido honshu kyushu shikoku kanto kansai tohoku
aichi hyogo kanagawa yokkaichi seoul busan pusan incheon daegu daejeon gwangju ulsan changwon
pohang geoje gumi suwon yeosu gyeonggi gangwon jeju gyeongsang jeolla chungcheong gunsan mokpo
pyeongtaek hwaseong cheonan cheongju gimhae
""",
    # Central Asia, the Caucasus, Russia and Mongolia
    """
almaty astana tashkent samarkand bishkek dushanbe ashgabat baku tbilisi batumi poti yerevan
aktau atyrau karaganda shymkent kazakh kazakhstani uzbek turkmen kyrgyz kyrgyzstan tajik
tajikistan azeri azerbaijani armenian georgian caucasus caspian moscow novorossiysk vladivostok
murmansk siberia siberian urals kyiv kiev odesa kharkiv dnipro lviv minsk belarus belarusian
ukrainian ulaanbaatar mongolia mongolian
""",
    # East Africa
    """
burundi djibouti somaliland mozambique madagascar seychelles comoros malawi kenyan tanzanian
ugandan rwandan burundian ethiopian eritrean djiboutian somali sudanese mozambican malagasy
mauritian seychellois malawian nairobi mombasa kisumu nakuru eldoret thika lamu dodoma arusha
zanzibar mwanza tanga mtwara kampala entebbe jinja mbarara gulu kigali bujumbura hawassa mekelle
mogadishu berbera hargeisa bosaso kismayo khartoum omdurman maputo beira nacala pemba
antananarivo toamasina lilongwe blantyre
""",
    # West, Central, North and Southern Africa
    """
botswana namibia congo gabon cameroon guinea senegal niger benin togo liberia gambia mauritania
morocco lesotho eswatini swaziland zambian zimbabwean botswanan namibian angolan congolese
gabonese cameroonian guinean nigerian ghanaian ivorian senegalese malian nigerien beninese
togolese liberian gambian mauritanian moroccan algerian tunisian libyan chadian burkinabe lusaka
ndola kitwe copperbelt solwezi harare bulawayo gaborone windhoek luanda lobito kinshasa
lubumbashi kolwezi brazzaville libreville douala yaounde yaoundé lagos abuja kano ibadan onitsha
kaduna enugu warri calabar lekki apapa onne ikeja ogun kwara accra kumasi tema takoradi abidjan
dakar bamako ouagadougou niamey cotonou lome lomé monrovia freetown banjul nouakchott conakry
casablanca rabat tangier tanger marrakech marrakesh fez fes agadir algiers oran tunis sfax
benghazi misrata johannesburg pretoria durban gqeberha gauteng kwazulu natal sandton saldanha
mpumalanga limpopo highveld sahel sahara saharan subsaharan swahili hausa yoruba igbo amharic
afrikaans francophone anglophone lusophone
""",
    # The UK and Europe: countries, peoples and regions
    """
wales holland luxembourg liechtenstein monaco andorra czechia slovenia bosnia herzegovina
montenegro macedonia kosovo moldova latvia lithuania scottish welsh belgian maltese cypriot
danish finnish icelandic slovak slovenian hungarian romanian bulgarian croatian serbian bosnian
albanian macedonian moldovan estonian latvian lithuanian benelux balkans balkan baltics
mediterranean adriatic schengen midlands yorkshire lancashire ulster bavaria bavarian saxony
rhine rhineland ruhr lombardy catalonia catalan andalusia flanders flemish wallonia walloon
normandy provence tuscany sicily sicilian sardinia corsica crete
""",
    # The UK and Europe: cities and ports
    """
manchester birmingham liverpool leeds glasgow edinburgh bristol cardiff belfast southampton
felixstowe dover aberdeen sheffield newcastle nottingham leicester coventry portsmouth plymouth
cambridge paris marseille toulouse bordeaux lille strasbourg nantes berlin hamburg munich
münchen frankfurt cologne köln stuttgart düsseldorf dusseldorf dortmund essen bremen bremerhaven
hannover hanover leipzig dresden nuremberg duisburg rome turin naples genoa venice bologna
trieste palermo madrid barcelona seville bilbao algeciras malaga zaragoza lisbon porto sines
amsterdam rotterdam antwerp brussels ghent zeebrugge zurich bern vienna linz prague brno
bratislava budapest warsaw krakow gdansk gdynia wroclaw poznan lodz bucharest varna belgrade
zagreb rijeka ljubljana koper sarajevo skopje tirana athens piraeus thessaloniki nicosia
limassol larnaca valletta copenhagen aarhus oslo stavanger stockholm gothenburg malmo helsinki
tallinn riga vilnius reykjavik
""",
    # The United States
    """
alabama alaska arizona arkansas california colorado connecticut delaware florida hawaii idaho
illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan minnesota
mississippi missouri nebraska nevada ohio oklahoma oregon pennsylvania tennessee texas utah
vermont wisconsin wyoming chicago seattle boston atlanta miami philadelphia detroit pittsburgh
baltimore manhattan midwest midwestern permian texan californian hawaiian alaskan
""",
    # The Americas, the Caribbean and the offshore centres
    """
venezuela ecuador bolivia paraguay uruguay panama cuba jamaica bahamas bermuda cayman caymans
barbados trinidad guyana suriname curacao anguilla belize vanuatu samoa jersey guernsey
gibraltar mexican argentine argentinian chilean colombian peruvian venezuelan ecuadorian
bolivian paraguayan uruguayan panamanian cuban jamaican caymanian bermudian bahamian barbadian
trinidadian guyanese haitian bogota caracas quito montevideo havana georgetown monterrey
guadalajara tijuana manaus recife fortaleza curitiba brasilia valparaiso callao cartagena
barranquilla medellin guayaquil toronto montreal vancouver calgary ontario quebec manitoba
saskatchewan ottawa winnipeg edmonton
""",
    # Oceania
    """
melbourne brisbane canberra queensland tasmania pilbara auckland oceania australasia fijian
samoan
""",
    # Generic place words of the markets' languages
    """
kuala sungai bukit pulau tanjung tanjong teluk kampung kampong taman jalan batu pasir desa
kawasan pelabuhan kabupaten provinsi daerah negeri wilayah persekutuan chowk marg mahalle liman
bölge bolge nakhon barangay upazila zila zilla pourashava ksa mena gcc apac emea
""")

PLACE_PHRASES: frozenset[str] = _phrases(
    # The UAE
    """
abu dhabi
ras al khaimah
umm al quwain
al ain
jebel ali
khor fakkan
dubai south
business bay
palm jumeirah
dubai marina
downtown dubai
al quoz
bur dubai
dubai silicon oasis
dubai industrial city
jumeirah lakes towers
al barsha
dubai creek
dubai media city
dubai internet city
dubai healthcare city
dubai maritime city
dubai world central
khalifa port
khalifa industrial zone
mina zayed
mina rashid
port rashid
sheikh zayed road
al dhafra
al ruwais
hamriyah free zone
ajman free zone
fujairah free zone
jebel ali free zone
jebel ali port
dubai airport free zone
abu dhabi global market
dubai international financial centre
northern emirates
""",
    # Saudi Arabia
    """
saudi arabia
king abdullah financial district
king abdullah economic city
king abdulaziz port
king fahd industrial port
king fahd causeway
jeddah islamic port
jubail industrial city
yanbu industrial city
ras tanura
ras al khair
al khobar
al jubail
al ahsa
al hasa
al qassim
al kharj
al jouf
al bahah
hafar al batin
eastern province
northern borders
red sea
red sea coast
""",
    # Qatar, Kuwait, Bahrain, Oman and the Gulf waters
    """
ras laffan
al wakrah
al khor
al rayyan
hamad port
ras bufontas
umm alhoul
mesaieed industrial city
lusail city
qatar financial centre
kuwait city
mina al ahmadi
shuwaikh port
shuaiba port
al zour
mina salman
khalifa bin salman port
salalah port
port of salalah
sohar port
sohar freezone
duqm special economic zone
al batinah
al dhahirah
al wusta
rusayl industrial estate
arabian gulf
persian gulf
gulf of oman
strait of hormuz
arabian sea
arabian peninsula
middle east
united arab emirates
""",
    # India
    """
tamil nadu
uttar pradesh
madhya pradesh
andhra pradesh
arunachal pradesh
himachal pradesh
west bengal
jammu and kashmir
dadra and nagar haveli
daman and diu
andaman and nicobar
navi mumbai
greater mumbai
new delhi
greater noida
port blair
nhava sheva
jawaharlal nehru port
mandi gobindgarh
gift city
delhi ncr
national capital region
western ghats
eastern ghats
deccan plateau
konkan coast
malabar coast
coromandel coast
chota nagpur
gangetic plain
indo gangetic plain
north east india
northeast india
south india
north india
bandra kurla complex
lower parel
electronic city
hitec city
cyber city
salt lake
kolkata port
haldia dock
paradip port
kandla port
mundra port
hazira port
krishnapatnam port
cochin port
kakinada port
ennore port
mormugao port
new mangalore port
rann of kutch
thar desert
""",
    # Pakistan, Bangladesh, Sri Lanka and Nepal
    """
khyber pakhtunkhwa
gilgit baltistan
azad kashmir
azad jammu and kashmir
port qasim
korangi industrial area
gwadar port
karachi port
chittagong port
chattogram port
mongla port
payra port
old dhaka
sri lanka
nuwara eliya
colombo port city
hambantota port
kathmandu valley
""",
    # Malaysia, Singapore and Brunei
    """
kuala lumpur
johor bahru
negeri sembilan
pulau pinang
petaling jaya
kota kinabalu
alor setar
alor star
kota bharu
pasir gudang
tanjung pelepas
port klang
batu pahat
kuala terengganu
sungai petani
klang valley
east malaysia
west malaysia
peninsular malaysia
jurong island
pasir panjang
tanjong pagar
marina bay
raffles place
paya lebar
toa payoh
ang mo kio
bukit timah
pasir ris
jurong east
jurong west
changi airport
tuas port
pulau bukom
orchard road
bandar seri begawan
""",
    # Indonesia
    """
tanjung priok
tanjung perak
nusa tenggara
bangka belitung
east java
west java
central java
north sumatra
south sumatra
east kalimantan
south kalimantan
west kalimantan
central kalimantan
north kalimantan
south sulawesi
north sulawesi
central sulawesi
west papua
jawa timur
jawa barat
jawa tengah
sumatera utara
kalimantan timur
kutai kartanegara
greater jakarta
""",
    # Thailand, Vietnam, the Philippines and their neighbours
    """
laem chabang
map ta phut
chiang mai
chiang rai
samut prakan
samut sakhon
pathum thani
hat yai
khon kaen
nakhon ratchasima
udon thani
surat thani
ubon ratchathani
nakhon pathom
eastern seaboard
eastern economic corridor
ho chi minh city
hai phong
da nang
can tho
bien hoa
dong nai
ba ria vung tau
vung tau
bac ninh
nha trang
mekong delta
red river delta
cai mep
vung ang
metro manila
quezon city
cagayan de oro
general santos
clark freeport
subic bay
central luzon
nueva ecija
phnom penh
siem reap
luang prabang
east timor
timor leste
papua new guinea
""",
    # China, Hong Kong, Japan and Korea
    """
hong kong
new territories
kwai chung
tsing yi
causeway bay
wan chai
inner mongolia
pearl river delta
yangtze river delta
greater bay area
bohai rim
south korea
north korea
""",
    # Asia as regions
    """
central asia
south asia
southeast asia
south east asia
east asia
asia pacific
west asia
indian subcontinent
indian ocean
south china sea
bay of bengal
""",
    # Africa
    """
north africa
east africa
west africa
southern africa
central africa
horn of africa
sub saharan africa
dar es salaam
addis ababa
dire dawa
port sudan
port louis
walvis bay
port harcourt
cape town
richards bay
south africa
ivory coast
cote d'ivoire
côte d'ivoire
burkina faso
sierra leone
equatorial guinea
south sudan
cabo verde
cape verde
""",
    # Egypt, the Levant and Iran
    """
tel aviv
west bank
dead sea
mount lebanon
bekaa valley
port said
sharm el sheikh
ain sokhna
suez canal
new administrative capital
upper egypt
nile delta
borg el arab
new cairo
umm qasr
""",
    # The UK and Europe
    """
united kingdom
great britain
northern ireland
isle of man
channel islands
czech republic
north macedonia
san marino
canary wharf
city of london
le havre
saint petersburg
st petersburg
black sea
north sea
baltic sea
eastern europe
western europe
central europe
southern europe
northern europe
european union
euro area
""",
    # The Americas and Oceania
    """
united states
new york
new jersey
new hampshire
new mexico
north carolina
south carolina
north dakota
south dakota
west virginia
rhode island
washington dc
los angeles
san francisco
san diego
las vegas
new orleans
silicon valley
wall street
gulf coast
puerto rico
sao paulo
são paulo
rio de janeiro
buenos aires
mexico city
panama city
costa rica
el salvador
dominican republic
latin america
south america
north america
central america
cayman islands
british virgin islands
virgin islands
trinidad and tobago
new zealand
western australia
new south wales
british columbia
""")

INSTITUTIONS: frozenset[str] = _words(
    # India: regulators, tribunals, boards and market bodies
    """
rbi sebi irdai irda pfrda nhb nabard sidbi fssai cdsco dcgi nppa trai cerc serc pngrb aerb dgca
dgft cbic cbdt mca roc nclt nclat drt drat ibbi cci fiu sfio cag cbi dpiit dipp kvic ifsca amfi
fedai fimmda ngt wdra dgtr ugc aicte naac esic nse bse mcx ncdex iex lok adalat sabha vidhan
aayog parishad samiti pradhikaran mantralaya vibhag kendriya rashtriya bharatiya rajya
""",
    # Pakistan, Bangladesh, Sri Lanka and Nepal
    """
sbp secp psx fbr nepra ogra drap bsec dse cse bida beza bepza bgmea bkmea idra rjsc cbsl ircsl
nrb rastra sebon nepse
""",
    # The Gulf: central banks, regulators, exchanges and free-zone authorities
    """
cbuae sca dfsa fsra adgm difc jafza dafza rakez kizad hfza ifza zatca gazt sagia modon rcjy fta
ded dld rera qfma qfcra qfc qfza qcb cbb cbk cbo opaz sezad madayn adx dfm dgcx tadawul nomu
boursa msx qse khda adek dha mohap sfda baladiya baladiyah majlis
""",
    # Malaysia, Singapore and Indonesia
    """
bnm negara ssm suruhanjaya sekuriti lhdn mida matrade lfsa bursa pidm mpob mpoc jakim felda mas
acra iras edb hdb ura mpa imda siac sicc sgx ojk otoritas keuangan idx bkpm bapepam lps ppatk
djp bpom kemenkeu kadin mui badan lembaga kementerian majelis komisi pusat kerajaan jabatan
kastam cukai
""",
    # Thailand, Vietnam and the Philippines
    """
boi dbd oic amlo ieat sbv ssc hose hnx mpi bsp bangko pilipinas pse peza pdic amlc sbma dti
""",
    # Turkey
    """
bddk spk tcmb cbrt bist borsa tmsf masak gib epdk btk kosgeb tobb tuik kurumu kurulu borsası
piyasası hazine maliye gümrük gumruk
""",
    # Egypt, Jordan, Lebanon and Iran
    """
cbe egx gafi sczone aseza bdl liban markazi
""",
    # Africa
    """
kra cbn bog gse gra bou rdb ecx sarb fsca sars cipc jse brvm bceao beac afreximbank afdb ecowas
sadc comesa eac uemoa waemu cemac
""",
    # The UK and Europe
    """
fca pra boe lse hmrc ofgem ofwat ofcom sfo ukef lcia lme eba eiopa ecb eib ebrd bafin amf consob
cnmv afm finma bundesbank banque bourse borse börse bolsa
""",
    # The US
    """
sec fed fomc occ fdic cfpb cftc finra nyse nasdaq irs fincen ofac usda epa ferc sba fhfa cfius
naic aicpa pcaob fasb
""",
    # China, Hong Kong, Japan and Korea
    """
pboc csrc cbirc nfra ndrc mofcom sasac szse hkex hkma sfc boj fsa jpx meti jetro bok krx kotra
pmda nmpa
""",
    # Multilateral lenders, standard setters, trade blocs and arbitral bodies
    """
imf ifc adb aiib isdb itfc iciec miga ibrd icsid unctad undp unido fao wto oecd opec ofid afesd
badea bis fsb bcbs iais ifsb aaoifi iifm fatf iosco iasb usaid fcdo asean saarc bimstec gcc apec
brics mercosur nafta usmca afcfta icc diac scca aiac qicca bcdr crcica hkiac uncitral pca
mahkamah
""",
    # AML standard setters and the FATF's regional bodies: "the Wolfsberg Group"
    """
wolfsberg egmont moneyval menafatf esaamlg giaba gafilat cfatf
""",
    # More exchanges and financial centres, for a company listed on one: an SGX-listed Ltd
    """
aim set asx tsx ngx ase ifsc
""")

DESCRIPTORS: frozenset[str] = _words(
    # Kinds of legal structure, licence and ownership
    """
mainland onshore offshore free zone freezone professional civil trading general commercial
industrial dormant shelf orphan nominee listed unlisted quoted unquoted dual-listed private
public privately publicly exempt exempted branch representative sole single-owner single-member
one-person one-man liability joint stock closed open simplified prescribed recognised recognized
restricted registered licensed regulated foreign domestic local resident non-resident
nonresident subsidiary parent affiliated wholly-owned majority-owned minority-owned state-owned
government-owned government-linked family-owned foreign-owned closely widely held multinational
captive segregated protected cell mutual cooperative co-operative charitable nonprofit
non-profit statutory deemed unlimited guarantee partnership proprietorship producer virtual
bonded export-oriented holdco opco propco bidco topco midco finco free-zone single-shareholder
sole-shareholder
""",
    # Kinds of zone a company is set up in
    """
sez eou epz ftz ftwz qiz
""")

BUSINESS: frozenset[str] = _words(
    # Islamic finance and takaful
    """
takaful retakaful sukuk sukuks murabaha murabahah murabahas tawarruq ijara ijarah istisna
istisnaa istisna'a musharaka musharakah musyarakah mudaraba mudarabah mudharabah modaraba
modarabas mudarib wakala wakalah qard qardh ujrah wadiah kafala kafalah riba gharar maysir fatwa
fatwas zakat zakatable waqf awqaf musawamah tabarru urbun arbun istijrar inah maqasid fiqh
syariah shari'ah haram hawala hundi hundis
""",
    # India: MSME, agriculture, land records and informal finance
    """
kirana kiranas mandi mandis arhtiya arhtiyas arhatiya arhti aadhaar aadhar khadi khandsari
jaggery beedi bidi maida besan suji sooji basmati kharif gaushala goshala sahakari samitis
panchayat panchayats patta khata jamabandi khasra khatauni girdawari pahani adangal benami
krishi garib atmanirbhar svanidhi bandh hartal godown godowns pucca pukka kutcha chawl tehsildar
talathi lekhpal challan challans namkeen bhujia papad masala masalas paneer mithai agarbatti
gutka gutkha zarda haat paisa paise
""",
    # Currencies of the markets
    """
rupee rupees ringgit rupiah baht peso pesos dirham dirhams riyal riyals rial rials dinar dinars
lira liras renminbi shilling shillings naira cedi cedis kwacha birr franc francs baisa baiza
fils halala ngultrum rufiyaa kyat riel tenge manat hryvnia zloty forint koruna krona krone
kronor rouble ruble
""",
    # Textiles
    """
powerloom powerlooms shuttleless airjet waterjet rapier spindle spindles spindleage loom looms
greige madeups saree sarees dhoti kurta kapas lint cottonseed linter elastane hessian sacking
cocoon cocoons worsted embroidery zari chikankari bandhani ikat batik songket jamdani coir
""",
    # Steel, metals, cement and mining
    """
blooms slab slabs pellet pellets sinter coking ferroalloy ferroalloys ferrochrome ferromanganese
silicomanganese manganese chromite nickel cobalt lithium vanadium molybdenum tungsten galvanised
galvanized tinplate wirerod wirerods joists girders structurals seamless ladle tundish caster
casters rerolling rerollers reroller shredded metallurgical beneficiation pelletisation
pelletization slag flyash grinding pozzolana pozzolanic laterite alumina potline anode anodes
cathode cathodes tailings petcoke
""",
    # Pharmaceuticals and healthcare
    """
intermediates formulation formulations therapeutic therapeutics oncology dermatology
antidiabetic infectives nutraceuticals ayurvedic unani siddha homeopathy homoeopathy ayush
detailing bioequivalence molecule molecules exclusivity pathology radiology dialysis tertiary
quaternary multispecialty superspecialty arpob
""",
    # Oil, gas, power and chemicals
    """
hydel hydropower rooftop regas regasification murban naphtha bitumen cracker ethylene propylene
polypropylene polyethylene butadiene benzene toluene xylene paraxylene methanol ammonia urea
phosphate phosphoric sulphur sulfur caustic chloralkali soda melamine glycol olefins aromatics
petchem dyestuff dyestuffs agrochem fluorochemicals refrigerant refrigerants chlorine bromine
iodine surfactants acetic phenol acetone aniline nitric sulphuric sulfuric hydrochloric peroxide
epoxy polyols oleochemicals olein stearin
""",
    # Agriculture, plantations and food
    """
jowar bajra ragi maize millets chana arhar toor moong urad masoor mustard groundnut soybean
soyabean sesame castor guar isabgol cumin jeera turmeric cardamom chilli chillies copra areca
arecanut betel molasses bagasse vannamei fishmeal broiler broilers milch fodder silage harvester
harvesters sprinkler robusta arabica latex polki hallmarking karat carat
""",
    # Gulf trade, real estate and logistics
    """
reexport reexports transhipment transshipment entrepot forwarder forwarders manifest demurrage
chandling chandlers dhow dhows foodstuff foodstuffs fitout iqama emiratisation emiratization
saudisation saudization omanisation omanization qatarisation qatarization kuwaitisation
bahrainisation nitaqat ejari musataha usufruct excise abaya oud umrah pilgrim pilgrims
pilgrimage revpar serviced homestay timeshare strata townhouse townhouses plotted allottee
allottees breakbulk roro feeder chartering charterer charterers laytime pilotage dredger
dredgers drydock shipbreaking reefer reefers sagarmala bharatmala incoterms fidic notarised
notarized attested attestation apostille
""",
    # Malaysia and Indonesia
    """
bumiputera bumiputra koperasi syarikat perniagaan perusahaan perdagangan pembinaan kejuruteraan
pengangkutan perkhidmatan pelaburan hartanah perladangan kewangan pembangunan permodalan kecil
menengah mikro warung pasar pembiayaan simpan pinjam pinjaman kredit agunan jaminan fidusia
tanggungan sertifikat notaris amdal bahasa
""",
    # Turkey
    """
kredi banka bankası teminat kefil kefalet ipotek rehin senet fatura vergi borç borc alacak
sermaye ortaklık ortaklik sanayi ticaret pazarlama ithalat ihracat inşaat insaat gıda gida
tekstil otomotiv enerji madencilik lojistik turizm yatırım yatirim sigorta faktoring finansman
katılım katilim döviz doviz tahvil eurobond eurobonds kooperatif esnaf serbest tersane çimento
cimento tarım tarim elektrik dağıtım dagitim üretim uretim taahhüt taahhut müteahhit muteahhit
ihale kamu
""",
    # Pakistan, Bangladesh, Sri Lanka, Nepal, the Philippines, Iran and Africa
    """
ushr boro dhukuti bonyad sacco saccos chama susu tontine matatu boda wilful
""")

GENERAL: frozenset[str] = _words(
    # Festivals, seasons and the calendar
    """
ramadan eid diwali deepavali navratri pongal onam holi christmas songkran nowruz hijri festive
monsoon monsoons cyclone cyclones heatwave heatwaves drought droughts
""",
    # Currencies and crops that are also personal names: everyday words, not business words
    """
rand yen taka sterling paddy millet sabah dal dals rabi
""",
    # Places that are also common given names ("Eng. Haifa ...", "Capt. Najaf ..."):
    # everyday words, not places; "al qassim" stays a place phrase
    """
qassim taif abha najaf anbar zarqa haifa sohag gaya
""",
    # Scale words of the markets' languages
    """
milyon milyar trilyon juta ribu miliar triliun
""")

ACRONYMS: frozenset[str] = _words(
    # Regulators, exchanges and authorities of the markets
    """
SECP SBP FBR NEPRA OGRA DRAP CPEC BSEC BIDA BEZA BEPZA BGMEA BKMEA IDRA RJSC CBSL NEPSE SEBON
BNM SSM LHDN MIDA MATRADE LFSA PIDM MPOB MPOC JAKIM MAS ACRA IRAS EDB HDB URA MPA IMDA SIAC SICC
SGX OJK IDX BKPM LPS PPATK DJP BPOM KADIN MUI SBV SSC HOSE HNX MPI BSP PSE PEZA BIR PDIC AMLC
SBMA DTI NEDA BDDK SPK TCMB CBRT BIST TMSF MASAK EPDK BTK KOSGEB TOBB TUIK CBE EGX GAFI SCZONE
ASEZA BDL CBI KRA CBN BOG GSE GRA BOU RDB ECX SARB FSCA SARS CIPC JSE BRVM BCEAO BEAC FCA PRA
BOE LSE HMRC OFGEM OFWAT OFCOM SFO UKEF LCIA EBA EIOPA BAFIN AMF CONSOB FINMA SEC FED FOMC OCC
FDIC CFPB CFTC FINRA NYSE NASDAQ IRS FINCEN OFAC USDA EPA FERC SBA FHFA CFIUS NAIC AICPA PCAOB
FASB PBOC CSRC CBIRC NFRA NDRC MOFCOM SASAC SZSE HKEX HKMA SFC BOJ FSA JPX METI JETRO BOK KRX
KOTRA ISDB ITFC ICIEC AFDB AFREXIMBANK MIGA IBRD ICSID UNCTAD UNDP UNIDO FAO OFID AFESD BADEA
BCBS IAIS IFSB AAOIFI IIFM FATF IOSCO IASB USAID FCDO ECOWAS SADC COMESA EAC UEMOA WAEMU CEMAC
BIMSTEC APEC MERCOSUR NAFTA USMCA AFCFTA ICC DIAC SCCA AIAC QICCA BCDR CRCICA HKIAC UNCITRAL SCA
ZATCA GAZT MISA SAGIA MODON RCJY FTA DED DLD QFMA QFCRA QFC QFZA OPAZ SEZAD DAFZA HFZA IFZA DGCX
NOMU MSX QSE KHDA ADEK SFDA DHA MOHAP PFRDA FSSAI CDSCO DCGI NPPA TRAI AERB DGCA CBIC CBDT IBBI
CCI FIU SFIO CAG DPIIT DIPP KVIC IFSCA AMFI FEDAI FIMMDA NGT DRAT WDRA DGTR UGC AICTE NAAC ESIC
NCDEX PMDA NMPA MHRA
""",
    # Places, zones and districts
    """
NITI KSA RAK UAQ JLT DHCC KAFD KAEC DMIC NIMZ FTWZ MMLP QIZ OSB IFSC
""",
    # Indian banking, MSME, agriculture, tax and payments
    """
PMEGP PMMY KCC SHG SHGS JLG JLGS PACS DCCB RRB RRBS UCB UCBS MSP APMC PDS GECL CGFMU WCDL WCTL
PCFC FCNR NRE EDPMS IDPMS BRC FIRC LRS ODI ODA FEMA ILAAP PCA EWS OTS ICA JLF SDR IRAC CRILC
CERSAI UPI IMPS NEFT RTGS NACH ECS BNPL AEPS BBPS CKYC EKYC VKYC VCIP DPDP IGST CGST SGST UTGST
RCM GSTR ITR MAT DDT STT LTCG STCG AOP UDIN HSN SAC BCD AIDC SWS CVD QCO ISI DPR BOQ IPC PBG EMD
APG UCP URDG ISBP FIDIC MEP NVOCC PMJAY CGHS ECHS NABH NABL ARPOB ALOS IPD OPD ICU IVF CBSE ICSE
IGCSE AYUSH HUID SGB GML JDA LRD WPS
""",
    # Sector and product acronyms of the markets
    """
RMG EPZ TUFS RODTEP ROSCTL MMF PFY PSF VSF PTA CRCA ERW LSAW HSAW BOF HMS GGBS ANDA DMF CGMP EIR
OAI VAI NLEM DPCO MRP OTC PCD ARPU ITES BPO KPO LCV MHCV SCV HCV ICV BEV PHEV ROR LCOE FSRU NELP
APM HPHT WTI ATF HSD SKO GRM DAP NPK MOP SSP ZLD ETP CETP STP CPO PKO FFB RBD ISPO MSPO OER IUP
IUPK RKEF HPAL GCV DMO HGU HGB NPWP PPN PPH TKDN GLC GLCS GLIC UMKM UKM IKM BUMN BUMD BPR BPRS
BMT MFB OFW SFRS MFRS PSAK TFRS PFRS SLFRS MICE KDV SGK KOBI LBP VND AGOA
""")
