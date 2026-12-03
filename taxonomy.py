"""Shared primary categories and initial bilingual CMS subcategories."""
import re


def slugify(value):
    return re.sub(r'[^a-z0-9]+', '-', value.lower()).strip('-')


PRIMARY = (
    ('CAT-001', 'National', 'national-news', 'National News', 'Habari za Kitaifa'),
    ('CAT-002', 'World', 'world-news', 'World News', 'Habari za Dunia'),
    ('CAT-003', 'Politics & Governance', 'politics-governance', 'Politics & Governance', 'Siasa na Utawala'),
    ('CAT-004', 'Business', 'business-economy', 'Business & Economy', 'Biashara na Uchumi'),
    ('CAT-005', 'Technology', 'technology-innovation', 'Technology & Innovation', 'Teknolojia na Ubunifu'),
    ('CAT-006', 'Education', 'education', 'Education', 'Elimu'),
    ('CAT-007', 'Health', 'health-wellness', 'Health & Wellness', 'Afya na Ustawi'),
    ('CAT-008', 'Sports', 'sports', 'Sports', 'Michezo'),
    ('CAT-009', 'Entertainment', 'entertainment', 'Entertainment', 'Burudani'),
    ('CAT-010', 'Lifestyle & Culture', 'lifestyle-culture', 'Lifestyle & Culture', 'Mtindo wa Maisha na Utamaduni'),
    ('CAT-011', 'Travel & Tourism', 'travel-tourism', 'Travel & Tourism', 'Safari na Utalii'),
    ('CAT-012', 'Environment & Climate', 'environment-climate', 'Environment & Climate', 'Mazingira na Tabianchi'),
    ('CAT-013', 'Science', 'science-research', 'Science & Research', 'Sayansi na Utafiti'),
    ('CAT-014', 'Society & Community', 'society-community', 'Society & Community', 'Jamii na Maendeleo'),
)
# Keep the original keys and order for mobile v1 clients and stored editorial scopes.
LEGACY = ['Top Stories', 'World', 'National', 'Business', 'Technology',
          'Entertainment', 'Sports', 'Science', 'Health']
TOPICS = LEGACY + [row[1] for row in PRIMARY if row[1] not in LEGACY]
CANONICAL = {'Top Stories': 'top-stories', **{key: slug for _, key, slug, _, _ in PRIMARY}}
TOPIC_ALIASES = {slugify(key): key for key in TOPICS}
TOPIC_ALIASES.update({slug: key for key, slug in CANONICAL.items()})
LABELS = {key: {'en': en, 'sw': sw} for _, key, _, en, sw in PRIMARY}
LABELS['Top Stories'] = {'en': 'Top Stories', 'sw': 'Habari Kuu'}
SPECS = {
    'National': 'Government/Serikali|Parliament/Bunge|Local Government/Serikali za Mitaa|Regional News/Habari za Mikoa|Breaking News/Habari Zinazochipuka',
    'World': 'Africa/Afrika|Europe/Ulaya|Asia/Asia|Americas/Amerika|Middle East/Mashariki ya Kati',
    'Politics & Governance': 'Elections/Uchaguzi|Political Parties/Vyama vya Siasa|Diplomacy/Diplomasia|Public Policy/Sera za Umma|Governance/Utawala',
    'Business': 'Banking/Huduma za Benki|Fintech/Teknolojia ya Fedha|SMEs/Biashara Ndogo na za Kati|Entrepreneurship/Ujasiriamali|Investment/Uwekezaji|Trade/Biashara|Markets/Masoko',
    'Technology': 'Artificial Intelligence/Akili Bandia|Startups/Kampuni Changa|Software/Programu|Cybersecurity/Usalama wa Mtandao|Telecommunications/Mawasiliano',
    'Education': 'Primary Education/Elimu ya Msingi|Secondary Education/Elimu ya Sekondari|Universities/Vyuo Vikuu|Scholarships/Ufadhili wa Masomo|Research/Utafiti',
    'Health': 'Public Health/Afya ya Umma|Hospitals/Hospitali|Medical Research/Utafiti wa Tiba|Nutrition/Lishe|Mental Health/Afya ya Akili',
    'Sports': 'Football/Soka|Athletics/Riadha|Basketball/Kikapu|Rugby/Raga|Cricket/Kriketi|Other Sports/Michezo Mingine',
    'Entertainment': 'Music/Muziki|Film/Filamu|Television/Televisheni|Celebrity News/Habari za Mastaa|Events/Matukio',
    'Lifestyle & Culture': 'Fashion/Mitindo|Food/Chakula|Arts/Sanaa|Heritage/Urithi|Books/Vitabu|Relationships/Mahusiano',
    'Travel & Tourism': 'Destinations/Maeneo ya Kutembelea|Hotels/Hoteli|Airlines/Mashirika ya Ndege|Tourism Investment/Uwekezaji wa Utalii|Travel Guides/Miongozo ya Safari',
    'Environment & Climate': 'Climate Change/Mabadiliko ya Tabianchi|Agriculture/Kilimo|Conservation/Uhifadhi|Renewable Energy/Nishati Jadidifu|Water/Maji',
    'Science': 'Space/Anga za Juu|Biology/Biolojia|Physics/Fizikia|Scientific Discoveries/Ugunduzi wa Kisayansi|Research/Utafiti',
    'Society & Community': 'Human Rights/Haki za Binadamu|Youth/Vijana|Women/Wanawake|Community Development/Maendeleo ya Jamii|Employment/Ajira',
}

# Apply only explicit topic cues for automatic tags. Editors can assign every active topic.
AUTO_CUES = {
    'fintech': ('fintech', 'mobile money', 'fedha kwa simu', 'malipo ya kidijitali'),
    'football': ('football', 'soccer', 'soka', 'ligi kuu'),
    'artificial-intelligence': ('artificial intelligence', 'akili bandia'),
    'climate-change': ('climate change', 'mabadiliko ya tabianchi'),
    'scholarships': ('scholarship', 'scholarships', 'ufadhili wa masomo'),
    'agriculture': ('agriculture', 'kilimo'),
    'elections': ('elections', 'uchaguzi'),
}


def localized_labels(language):
    code = 'sw' if language == 'Kiswahili' else 'en'
    return {key: labels[code] for key, labels in LABELS.items()}
