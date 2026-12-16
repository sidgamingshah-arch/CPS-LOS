"""Document endpoints: upload (+ upfront integrity/classification) and fetch."""
from __future__ import annotations

import copy
import logging
import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete as sql_delete, func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import db, object_store, output_locale
from app.ports.object_store import LocalObjectStore
from app.security import Permission, Principal, Role, current_principal, require
from app.services.documents import analyze_document, content_hash
from app.services import review_lines
from app.services.page_scope import normalise_kind, scope_counts
from app.services.periods import (
    bases_present, basis_values as _basis_values_of, concept_value as _concept_value,
    summable as _summable,
    edited_for as _edited_for, effective_basis,
    names_a_component, period_displays, slot_for, split_current_prior)
from app.services.reconcile import tie_status

router = APIRouter(prefix="/documents", tags=["documents"])

logger = logging.getLogger(__name__)

# EVERY `locale` PARAMETER BELOW COMES FROM `output_locale` (api/deps.py), NOT FROM Query("en").
# The ten locale-bearing routes in this file each declared their own literal `Query("en")`, so
# `[features] default_output_locale` — the one setting that names the output language — was read
# only by the GET /settings echo and applied by nothing: a deployment configured for "zh" served
# English statements, notes and exports while the Settings screen reported "zh". The dependency
# resolves `?locale=` first and the configured default second, so an explicit request is
# unchanged and the handlers below still receive a plain, already-effective locale string. The
# internal helpers keep their `locale: str = "en"` signatures — they are only ever called with a
# resolved value from one of these handlers.

_ELEVATED = {Role.ADMIN, Role.REVIEWER}  # roles that work across the whole queue


def _can_access(doc, principal: Principal) -> bool:
    """A document is visible to its uploader, and to reviewers/admins who work every
    analyst's queue. Ownerless (legacy/seeded) documents stay open."""
    return principal.role in _ELEVATED or not doc.owner or doc.owner == principal.username


def authorized_document(
    document_id: str,
    session: Session = Depends(db),
    principal: Principal = Depends(current_principal),
):
    """Resolve a document and enforce ownership. Returns 404 (not 403) for a document the
    caller may not see, so existence isn't leaked across tenants."""
    from app.db.models import Document

    row = session.get(Document, document_id)
    if row is None or not _can_access(row, principal):
        raise HTTPException(status_code=404, detail="Document not found")
    return row

# Bounded translations for the fixed vocabulary the real integrity/review surfaces emit, so
# a real run localizes like the demo path. Dynamic parts (source labels, finding messages)
# stay verbatim — they're data, not chrome.
_TR: dict[str, dict[str, str]] = {
    # KPI / Additional-items views
    "KPIs": {"zh": "关键指标", "ar": "المؤشرات الرئيسية", "fr": "Indicateurs clés"},
    "Computed KPIs": {"zh": "计算得出的关键指标", "ar": "مؤشرات محسوبة",
                      "fr": "Indicateurs calculés"},
    "Extracted, not on a statement": {"zh": "已提取，但不在报表中",
                                      "ar": "مستخرج، وليس في أي قائمة",
                                      "fr": "Extrait, hors états financiers"},
    "computed": {"zh": "计算值", "ar": "محسوب", "fr": "calculé"},
    "unmapped": {"zh": "未映射", "ar": "غير مُعيَّن", "fr": "non mappé"},
    "inputs not extracted": {"zh": "输入项未提取", "ar": "المدخلات غير مستخرجة",
                             "fr": "entrées non extraites"},
    "numerator": {"zh": "分子", "ar": "البسط", "fr": "numérateur"},
    "denominator": {"zh": "分母", "ar": "المقام", "fr": "dénominateur"},
    "Not mapped to any concept": {"zh": "未映射到任何概念", "ar": "غير مُعيَّن إلى أي مفهوم",
                                  "fr": "Non rattaché à un concept"},
    "Mapped, but not on any statement in this template":
        {"zh": "已映射，但不在此模板的任何报表中",
         "ar": "مُعيَّن، لكنه ليس في أي قائمة في هذا القالب",
         "fr": "Rattaché, mais absent des états de ce modèle"},
    # integrity grades
    "Not analyzed": {"zh": "未分析", "ar": "لم يُحلَّل", "fr": "Non analysé"},
    "Blocked": {"zh": "已阻止", "ar": "محظور", "fr": "Bloqué"},
    "Ready to extract": {"zh": "可提取", "ar": "جاهز للاستخراج", "fr": "Prêt à extraire"},
    "Minor issues": {"zh": "存在小问题", "ar": "مشكلات طفيفة", "fr": "Problèmes mineurs"},
    "Needs attention": {"zh": "需要关注", "ar": "يتطلب انتباهًا", "fr": "À vérifier"},
    # summaries
    "No integrity report is available for this document. Re-upload to run the pre-flight checks.":
        {"zh": "该文档没有可用的完整性报告。请重新上传以运行预检。",
         "ar": "لا يتوفر تقرير سلامة لهذا المستند. أعد الرفع لتشغيل الفحوصات المسبقة.",
         "fr": "Aucun rapport d'intégrité disponible pour ce document. Re-téléversez pour lancer les contrôles."},
    "Resolve the blocking issues before extracting.":
        {"zh": "请在提取前解决阻断性问题。", "ar": "عالج المشكلات الحاجبة قبل الاستخراج.",
         "fr": "Résolvez les problèmes bloquants avant l'extraction."},
    "No material issues detected.":
        {"zh": "未发现重大问题。", "ar": "لم تُكتشف مشكلات جوهرية.", "fr": "Aucun problème important détecté."},
    "Proceed with caution — review the flagged items.":
        {"zh": "请谨慎处理——请查看标记的项目。", "ar": "تابع بحذر — راجع العناصر المُعلَّمة.",
         "fr": "Procédez avec prudence — vérifiez les éléments signalés."},
    "Several issues detected — review before extracting.":
        {"zh": "发现多个问题——请在提取前查看。", "ar": "اكتُشفت عدة مشكلات — راجعها قبل الاستخراج.",
         "fr": "Plusieurs problèmes détectés — vérifiez avant l'extraction."},
    # stat labels / subs / values
    "Pages": {"zh": "页数", "ar": "الصفحات", "fr": "Pages"},
    "Document type": {"zh": "文档类型", "ar": "نوع المستند", "fr": "Type de document"},
    "Scanned pages": {"zh": "扫描页", "ar": "الصفحات الممسوحة", "fr": "Pages numérisées"},
    "Issues": {"zh": "问题", "ar": "المشكلات", "fr": "Problèmes"},
    "detected": {"zh": "已检测", "ar": "مكتشفة", "fr": "détectées"},
    "native vs scanned": {"zh": "原生与扫描", "ar": "أصلي مقابل ممسوح", "fr": "natif vs numérisé"},
    "need OCR": {"zh": "需要 OCR", "ar": "تحتاج OCR", "fr": "nécessitent l'OCR"},
    "found": {"zh": "已发现", "ar": "موجودة", "fr": "trouvés"},
    "not checked": {"zh": "未检查", "ar": "لم تُفحص", "fr": "non vérifié"},
    "Native": {"zh": "原生", "ar": "أصلي", "fr": "Natif"},
    "Scanned": {"zh": "扫描", "ar": "ممسوح", "fr": "Numérisé"},
    "Mixed": {"zh": "混合", "ar": "مختلط", "fr": "Mixte"},
    "Unknown": {"zh": "未知", "ar": "غير معروف", "fr": "Inconnu"},
    # statuses
    "Blocking": {"zh": "阻断", "ar": "حاجب", "fr": "Bloquant"},
    "Advisory": {"zh": "提示", "ar": "إرشادي", "fr": "Indicatif"},
    "Passed": {"zh": "通过", "ar": "ناجح", "fr": "Réussi"},
    # special
    "No issues detected": {"zh": "未发现问题", "ar": "لم تُكتشف مشكلات", "fr": "Aucun problème détecté"},
    "The document passed all integrity checks.":
        {"zh": "该文档通过了所有完整性检查。", "ar": "اجتاز المستند جميع فحوصات السلامة.",
         "fr": "Le document a réussi tous les contrôles d'intégrité."},
    "Integrity not available": {"zh": "无完整性信息", "ar": "السلامة غير متاحة", "fr": "Intégrité indisponible"},
    "This document has no stored pre-flight report.":
        {"zh": "该文档没有已存储的预检报告。", "ar": "لا يوجد تقرير مسبق مخزَّن لهذا المستند.",
         "fr": "Ce document n'a pas de rapport de contrôle enregistré."},
    # review
    "All": {"zh": "全部", "ar": "الكل", "fr": "Tous"},
    "Unmapped": {"zh": "未映射", "ar": "غير مُطابَق", "fr": "Non mappé"},
    "Low confidence": {"zh": "低置信度", "ar": "ثقة منخفضة", "fr": "Faible confiance"},
    "No canonical concept matched with confidence. Pick the correct template line item, "
    "or add an alias so future runs map it automatically.":
        {"zh": "没有可信匹配的规范概念。请选择正确的模板项目，或添加别名以便后续自动映射。",
         "ar": "لم يُطابَق أي مفهوم قياسي بثقة. اختر بند القالب الصحيح أو أضف اسمًا بديلًا ليُطابَق تلقائيًا لاحقًا.",
         "fr": "Aucun concept canonique n'a été associé avec confiance. Choisissez le bon poste du modèle, ou ajoutez un alias."},
    "The mapping is uncertain. Confirm the concept is correct or reassign it; the value and "
    "its source location are shown so you can verify against the document.":
        {"zh": "映射不确定。请确认概念是否正确或重新指定；已显示数值及其来源位置以便与文档核对。",
         "ar": "التطابق غير مؤكد. أكِّد صحة المفهوم أو أعِد تعيينه؛ تظهر القيمة وموقع مصدرها للتحقق مقابل المستند.",
         "fr": "Le mappage est incertain. Confirmez le concept ou réattribuez-le ; la valeur et sa source sont affichées pour vérification."},
}


_TR.update({
    "Unrecognized file format": {"zh": "无法识别的文件格式", "ar": "تنسيق ملف غير معروف", "fr": "Format de fichier non reconnu"},
    "File appears corrupt": {"zh": "文件似乎已损坏", "ar": "يبدو الملف تالفًا", "fr": "Le fichier semble corrompu"},
    "Password-protected document": {"zh": "受密码保护的文档", "ar": "مستند محمي بكلمة مرور", "fr": "Document protégé par mot de passe"},
    "Encrypted document": {"zh": "加密文档", "ar": "مستند مشفَّر", "fr": "Document chiffré"},
    "Mixed scanned and native pages": {"zh": "扫描页与原生页混合", "ar": "صفحات ممسوحة وأصلية مختلطة", "fr": "Pages numérisées et natives mélangées"},
    "Rotated page": {"zh": "页面旋转", "ar": "صفحة مُدارة", "fr": "Page pivotée"},
    "Inconsistent page dimensions": {"zh": "页面尺寸不一致", "ar": "أبعاد صفحات غير متسقة", "fr": "Dimensions de page incohérentes"},
    "Hidden worksheet": {"zh": "隐藏的工作表", "ar": "ورقة عمل مخفية", "fr": "Feuille masquée"},
    "No pages found": {"zh": "未找到页面", "ar": "لا توجد صفحات", "fr": "Aucune page trouvée"},
    "Blank page": {"zh": "空白页", "ar": "صفحة فارغة", "fr": "Page vierge"},
})


# structural validation (template rollups / identities)
_TR.update({
    "Figure does not equal its template components":
        {"zh": "数字与模板组成部分不符", "ar": "الرقم لا يساوي مكوناته في القالب",
         "fr": "Le montant ne correspond pas à ses composantes du modèle"},
    "Reported": {"zh": "已报告", "ar": "المُبلَّغ", "fr": "Déclaré"},
    "Sum of template components": {"zh": "模板组成部分合计", "ar": "مجموع مكونات القالب",
                                   "fr": "Somme des composantes du modèle"},
    "The reported figure does not equal the components the template says it is made of, so a "
    "value is on the wrong line. Check the components and the total against the document.":
        {"zh": "报告的数字与模板所述的组成部分不相等，说明某个数值被放在了错误的行。请将各组成部分及合计与文档核对。",
         "ar": "الرقم المُبلَّغ لا يساوي المكونات التي يحددها القالب، أي أن قيمة وُضعت في السطر الخطأ. راجع المكونات والمجموع مقابل المستند.",
         "fr": "Le montant déclaré ne correspond pas aux composantes définies par le modèle : une valeur est sur la mauvaise ligne. Vérifiez les composantes et le total dans le document."},
    "Flipping the sign of": {"zh": "改变符号的项目：", "ar": "قلب إشارة", "fr": "Inverser le signe de"},
    "would make it balance.": {"zh": "即可使其平衡。", "ar": "سيجعلها متوازنة.",
                               "fr": "permettrait d'équilibrer."},
})


# The inspector's note on a figure whose trail records its arithmetic. The working itself — each
# input's status and the verdict — is built client-side from `working1`/`working2`, so that it
# follows the units selector; this is the one sentence about it the server writes.
_TR.update({
    "Assembled by the {method} rule from the inputs below; each keeps its own figure and page — "
    "click one to jump to it in the document.":
        {"zh": "按 {method} 规则由下列各项组装；每一项都保留自己的数字和页码——点击即可跳转到文档中的位置。",
         "ar": "جُمِّع بقاعدة {method} من المدخلات أدناه؛ ويحتفظ كل منها برقمه وصفحته — انقر أيًّا "
               "منها للانتقال إليه في المستند.",
         "fr": "Assemblé par la règle {method} à partir des éléments ci-dessous ; chacun conserve "
               "son chiffre et sa page — cliquez sur l'un d'eux pour y accéder dans le document."},
})


# The Current/Prior fallback used when a filing's columns carry no printed header. Copied verbatim
# from services/export.py:36-37 so the two modules cannot drift: without these entries
# ``_t("Current", "zh")`` returned English, so a zh/ar/fr reader saw an English column header on
# every native-PDF statement and on every note detail.
_TR.update({
    "Current": {"zh": "本期", "ar": "الحالية", "fr": "Actuel"},
    "Prior": {"zh": "上期", "ar": "السابقة", "fr": "Précédent"},
})


# Coverage contract + review judgements. The coverage vocabulary is deliberately verbal rather
# than numeric ("Nothing verified", not "0%"): the whole point of services/coverage.py is that a
# count of passes read alone is how a barely-checked filing looks clean.
_TR.update({
    "All statements": {"zh": "所有报表", "ar": "جميع القوائم", "fr": "Tous les états"},
    # statement coverage statuses
    "Nothing verified": {"zh": "未验证任何项", "ar": "لم يُتحقَّق من شيء", "fr": "Rien de vérifié"},
    "Partly verified": {"zh": "部分已验证", "ar": "تم التحقق جزئيًا", "fr": "Partiellement vérifié"},
    "Failed": {"zh": "未通过", "ar": "فاشل", "fr": "En échec"},
    "Fully verified": {"zh": "全部已验证", "ar": "تم التحقق بالكامل", "fr": "Entièrement vérifié"},
    "Not in this filing": {"zh": "本次报告中不存在", "ar": "غير موجود في هذا التقرير",
                           "fr": "Absent de ce dépôt"},
    "Not read": {"zh": "未读取", "ar": "لم تُقرأ", "fr": "Non lu"},
    # skip-taxonomy buckets
    "Inputs not extracted": {"zh": "输入项未提取", "ar": "المدخلات غير مستخرجة",
                             "fr": "Entrées non extraites"},
    "better extraction would recover these":
        {"zh": "提升提取质量即可恢复这些关系", "ar": "استخراج أفضل سيستعيد هذه العلاقات",
         "fr": "une meilleure extraction les récupérerait"},
    "Fed by a derived value": {"zh": "由派生值驱动", "ar": "مُغذّى بقيمة مشتقة",
                               "fr": "Alimenté par une valeur dérivée"},
    "fed by a derived value — cannot fail, however good extraction gets":
        {"zh": "由派生值驱动——无论提取质量多高都不可能失败",
         "ar": "مُغذّى بقيمة مشتقة — لا يمكن أن يفشل، مهما تحسّن الاستخراج",
         "fr": "alimenté par une valeur dérivée — ne peut pas échouer, quelle que soit la qualité de l'extraction"},
    "Signs not established": {"zh": "符号方向未确立",
                              "ar": "اتجاه الإشارة غير ثابت",
                              "fr": "Signes non établis"},
    "the inputs are there, but neither the rulebook nor the filing says which way this section's "
    "figures are signed (its costs are not printed in parentheses), so adding them would not be "
    "the template's arithmetic":
        {"zh": "输入项齐备，但规则手册和报表都未表明本节数字的符号方向（其成本费用未以括号列示），直接相加并非模板的算式",
         "ar": "المدخلات متوفرة، لكن لا دليل القواعد ولا المستند يبيّن اتجاه إشارة أرقام هذا القسم "
               "(تكاليفه غير مطبوعة بين قوسين)، فجمعها ليس حساب القالب",
         "fr": "les entrées sont là, mais ni le référentiel ni le document n'indiquent le sens du "
               "signe des chiffres de cette section (ses charges ne sont pas imprimées entre "
               "parenthèses) : les additionner ne serait pas l'arithmétique du modèle"},
    "No printed subtotal": {"zh": "文档未打印小计", "ar": "لا يوجد مجموع فرعي مطبوع",
                            "fr": "Aucun sous-total imprimé"},
    "the filing prints no subtotal to reconcile against":
        {"zh": "该报告未打印可用于核对的小计", "ar": "لا يطبع التقرير مجموعًا فرعيًا للمطابقة",
         "fr": "le dépôt n'imprime aucun sous-total à rapprocher"},
    "Rule cannot run as authored": {"zh": "规则按当前写法无法运行",
                                    "ar": "القاعدة لا يمكن تشغيلها كما صيغت",
                                    "fr": "Règle inexécutable telle qu'écrite"},
    "the rule cannot run as authored — an authoring defect, not an extraction gap":
        {"zh": "该规则按当前写法无法运行——这是规则编写缺陷，而非提取缺口",
         "ar": "القاعدة لا يمكن تشغيلها كما صيغت — عيب في الصياغة، لا فجوة استخراج",
         "fr": "la règle ne peut pas s'exécuter telle qu'écrite — un défaut de rédaction, pas une lacune d'extraction"},
    "Unclassified skip reason": {"zh": "未分类的跳过原因", "ar": "سبب تجاوز غير مصنَّف",
                                 "fr": "Motif d'exclusion non classé"},
    "a new skip reason nobody has classified":
        {"zh": "出现了尚无人分类的新跳过原因", "ar": "سبب تجاوز جديد لم يصنّفه أحد",
         "fr": "un nouveau motif d'exclusion que personne n'a classé"},
    "Pages not read": {"zh": "页面未读取", "ar": "صفحات لم تُقرأ", "fr": "Pages non lues"},
    "counted — the statement's pages were not read on this run (left out of the page selection, "
    "section switched off, or scanned with no OCR), so nothing on it was checked":
        {"zh": "计入——本次运行未读取该报表的页面（已从页面选择中排除、所属部分已关闭，或为扫描页且未启用 OCR），"
               "因此其中没有任何内容经过校验",
         "ar": "محتسب — لم تُقرأ صفحات هذه القائمة في هذا التشغيل (مستبعدة من اختيار الصفحات، أو "
               "القسم موقوف، أو صفحة ممسوحة دون OCR)، فلم يُتحقَّق من شيء فيها",
         "fr": "compté — les pages de cet état n'ont pas été lues lors de cette exécution (exclues "
               "de la sélection de pages, section désactivée, ou page numérisée sans OCR) : rien n'y "
               "a été vérifié"},
    "Statement not in this filing": {"zh": "本次报告不含该报表",
                                     "ar": "القائمة غير موجودة في هذا التقرير",
                                     "fr": "État absent de ce dépôt"},
    "not counted — this filing has no such statement":
        {"zh": "不计入——本次报告没有该报表",
         "ar": "غير محتسب — لا توجد مثل هذه القائمة في هذا التقرير",
         "fr": "non compté — ce dépôt ne contient pas cet état"},
    # alarms
    "Blocking rule cannot be enforced": {"zh": "阻断性规则无法执行",
                                         "ar": "قاعدة حاجبة لا يمكن إنفاذها",
                                         "fr": "Règle bloquante inapplicable"},
    "declared blocking and cannot run as authored, so it fires on no filing — this filing was "
    "never checked against it.":
        {"zh": "该规则被声明为阻断性，但按当前写法无法运行，因此对任何报告都不会触发——本次报告从未据此检查。",
         "ar": "أُعلنت حاجبة ولا يمكن تشغيلها كما صيغت، فهي لا تُطلق على أي تقرير — ولم يُفحص هذا التقرير مقابلها أبدًا.",
         "fr": "déclarée bloquante et inexécutable telle qu'écrite : elle ne se déclenche sur aucun dépôt — ce dépôt n'a jamais été contrôlé par elle."},
    "Statement not read": {"zh": "该报表未被读取", "ar": "القائمة لم تُقرأ",
                           "fr": "État non lu"},
    "this statement's pages were not read on this run, so none of its relations could be checked. "
    "The filing may well print it: read its pages to check it.":
        {"zh": "本次运行未读取该报表的页面，因此其关系均无法校验。报告很可能包含该报表：读取其页面后即可校验。",
         "ar": "لم تُقرأ صفحات هذه القائمة في هذا التشغيل، فلم يمكن التحقق من أي من علاقاتها. "
               "قد يتضمنها التقرير فعلًا: اقرأ صفحاتها للتحقق منها.",
         "fr": "les pages de cet état n'ont pas été lues lors de cette exécution : aucune de ses "
               "relations n'a pu être vérifiée. Le dépôt l'imprime peut-être : lisez ses pages pour "
               "le vérifier."},
    "Statement proved nothing": {"zh": "该报表未验证任何内容",
                                 "ar": "القائمة لم تُثبت شيئًا", "fr": "État sans aucune vérification"},
    "every relation declared for this statement was skipped, so it has no failures and has "
    "proved nothing.":
        {"zh": "为该报表声明的每一条关系都被跳过，因此它没有失败项，也没有验证任何内容。",
         "ar": "تم تجاوز كل علاقة مُعلنة لهذه القائمة، فلا توجد بها إخفاقات ولم تُثبت شيئًا.",
         "fr": "toutes les relations déclarées pour cet état ont été ignorées : il n'a aucun échec et n'a rien prouvé."},
    "Mostly checking its own arithmetic": {"zh": "多数只是在核对自身算术",
                                           "ar": "يتحقق في الغالب من حسابه الذاتي",
                                           "fr": "Vérifie surtout sa propre arithmétique"},
    "more relations were fed by derived values than were actually evaluated, so the validation "
    "layer is largely confirming its own arithmetic.":
        {"zh": "由派生值驱动的关系数量多于实际评估的关系数量，因此验证层多半只是在确认自身的算术。",
         "ar": "عدد العلاقات المُغذّاة بقيم مشتقة يفوق عدد ما تم تقييمه فعليًا، فطبقة التحقق تؤكد في الغالب حسابها الذاتي.",
         "fr": "plus de relations ont été alimentées par des valeurs dérivées qu'il n'y en a eu d'évaluées : la couche de validation confirme surtout sa propre arithmétique."},
    "Pipeline defect": {"zh": "流水线缺陷", "ar": "عيب في خط المعالجة", "fr": "Défaut de traitement"},
    "a rule that needs nothing of the filing still could not be run, so this is a defect in the "
    "pipeline or the rulebook rather than a fact about the document.":
        {"zh": "一条无需依赖报告内容的规则仍然无法运行，因此这是流水线或规则手册的缺陷，而不是关于该文档的事实。",
         "ar": "قاعدة لا تحتاج شيئًا من التقرير لم يُمكن تشغيلها، فهذا عيب في خط المعالجة أو في دليل القواعد وليس واقعة عن المستند.",
         "fr": "une règle qui n'exige rien du dépôt n'a pas pu s'exécuter : c'est un défaut du traitement ou du référentiel, pas un fait sur le document."},
    # coverage unavailable
    "This document has not been extracted, so no relation has been evaluated.":
        {"zh": "该文档尚未提取，因此没有评估任何关系。",
         "ar": "لم يُستخرج هذا المستند، لذا لم تُقيَّم أي علاقة.",
         "fr": "Ce document n'a pas été extrait : aucune relation n'a été évaluée."},
    "No template was attached to this run, so structural validation never ran.":
        {"zh": "本次运行未附加模板，因此结构性校验从未运行。",
         "ar": "لم يُرفق قالب بهذا التشغيل، لذا لم يُنفَّذ التحقق البنيوي إطلاقًا.",
         "fr": "Aucun modèle n'était attaché à ce traitement : la validation structurelle n'a jamais eu lieu."},
    "A template was attached but it declares no relation for this filing, so nothing was "
    "checked. That is an authoring gap, not a clean result.":
        {"zh": "已附加模板，但它没有为本次报告声明任何关系，因此什么都没有检查。这是规则编写的缺口，而不是干净的结果。",
         "ar": "أُرفق قالب لكنه لا يعلن أي علاقة لهذا التقرير، فلم يُفحص شيء. هذه فجوة صياغة، وليست نتيجة سليمة.",
         "fr": "Un modèle est attaché mais ne déclare aucune relation pour ce dépôt : rien n'a été contrôlé. C'est une lacune de rédaction, pas un résultat propre."},
    "The seeded sample project carries no structural validation run.":
        {"zh": "内置示例项目没有结构性校验运行记录。",
         "ar": "المشروع النموذجي المُهيَّأ لا يحتوي على تشغيل تحقق بنيوي.",
         "fr": "Le projet de démonstration ne comporte aucun traitement de validation structurelle."},
    # the flip-sign edit comment + the edited-inputs caveat
    "Sign flipped on the figure the structural check named as the one whose sign, reversed, "
    "would satisfy the relation":
        {"zh": "已对结构性校验指认的数字取反——该校验认为反转其符号即可使关系成立",
         "ar": "تم قلب إشارة الرقم الذي حدده التحقق البنيوي بأن عكس إشارته يُحقّق العلاقة",
         "fr": "Signe inversé sur le montant désigné par le contrôle structurel comme celui dont l'inversion satisferait la relation"},
    "A figure this relation uses has been edited since it was evaluated. The relation is "
    "re-evaluated on the next extraction.":
        {"zh": "该关系所用的某个数字在其评估之后被修改过。该关系将在下一次提取时重新评估。",
         "ar": "تم تعديل رقم تستخدمه هذه العلاقة بعد تقييمها. تُعاد تقييم العلاقة في الاستخراج التالي.",
         "fr": "Un montant utilisé par cette relation a été modifié depuis son évaluation. La relation sera réévaluée lors de la prochaine extraction."},
    # evidence-row labels for an accepted finding (same two-column shape as a check's `calc`).
    # Several of these are also the labels on the live check cards, which were reaching a
    # zh/ar/fr reader in English because they were never in this table.
    "Total assets": {"zh": "资产总计", "ar": "إجمالي الأصول", "fr": "Total de l'actif"},
    "Total equity and liabilities": {"zh": "权益与负债总计", "ar": "إجمالي حقوق الملكية والالتزامات",
                                     "fr": "Total du passif et des capitaux propres"},
    "Total equity per the balance sheet": {"zh": "资产负债表列示的权益总额",
                                           "ar": "إجمالي حقوق الملكية حسب الميزانية العمومية",
                                           "fr": "Total des capitaux propres selon le bilan"},
    "Difference": {"zh": "差额", "ar": "الفرق", "fr": "Écart"},
    "Face figure": {"zh": "表内数字", "ar": "الرقم في القائمة", "fr": "Montant au bilan"},
    "Residual": {"zh": "余额差", "ar": "المتبقي", "fr": "Résidu"},
    "Residual vs note total": {"zh": "与附注合计的差额", "ar": "المتبقي مقابل إجمالي الإيضاح",
                               "fr": "Résidu par rapport au total de la note"},
    "Yes": {"zh": "是", "ar": "نعم", "fr": "Oui"},
    "No": {"zh": "否", "ar": "لا", "fr": "Non"},
    "Closing balance": {"zh": "期末余额", "ar": "الرصيد الختامي", "fr": "Solde de clôture"},
    "Computed": {"zh": "计算值", "ar": "محسوب", "fr": "Calculé"},
    "Printed": {"zh": "文档打印值", "ar": "المطبوع", "fr": "Imprimé"},
    "Value": {"zh": "数值", "ar": "القيمة", "fr": "Valeur"},
    "Sign suspect": {"zh": "疑似符号错误项", "ar": "الإشارة المشتبه بها", "fr": "Signe suspect"},
    "Components": {"zh": "组成部分", "ar": "المكونات", "fr": "Composantes"},
    "Totals derived from the section subtotals":
        {"zh": "合计由各分节小计推导得出", "ar": "المجاميع مشتقة من المجاميع الفرعية للأقسام",
         "fr": "Totaux dérivés des sous-totaux de section"},
    # orphaned-judgement subject phrasing
    "Balance sheet identity": {"zh": "资产负债表恒等式", "ar": "معادلة الميزانية العمومية",
                               "fr": "Équation du bilan"},
    "Equity statement closing balance": {"zh": "权益变动表期末余额",
                                         "ar": "الرصيد الختامي لقائمة التغيرات في حقوق الملكية",
                                         "fr": "Solde de clôture de l'état des variations des capitaux propres"},
    "Note": {"zh": "附注", "ar": "إيضاح", "fr": "Note"},
    "Template relation": {"zh": "模板关系", "ar": "علاقة القالب", "fr": "Relation du modèle"},
    "Printed subtotal": {"zh": "打印的小计", "ar": "المجموع الفرعي المطبوع",
                         "fr": "Sous-total imprimé"},
    "Unverified subtotal": {"zh": "未验证的小计", "ar": "مجموع فرعي غير مُتحقَّق منه",
                            "fr": "Sous-total non vérifié"},
    "Unmapped line": {"zh": "未映射的行", "ar": "سطر غير مُعيَّن", "fr": "Ligne non rattachée"},
    "Low-confidence mapping": {"zh": "低置信度映射", "ar": "تعيين منخفض الثقة",
                               "fr": "Rattachement à faible confiance"},
    "A finding that is no longer raised": {"zh": "已不再提出的问题",
                                           "ar": "ملاحظة لم تُعد تُرفع",
                                           "fr": "Une anomalie qui n'est plus signalée"},
})


# The printed row that explains a calculated line's difference (services/gap_explanation.py), and
# the re-mapped-input caveat beside the edited one above. WHOLE SENTENCES with no interpolation: the
# row's caption, page and figures travel as data beside them (`explained_by`), so a caption read off
# the page never enters a translated string.
_EXPLAINED_CLOSES = (
    "This printed row reaches no line of the template, and its figures account for the whole of "
    "this difference in both periods. Map it to a line this total is built from and the total is "
    "computed again.")
_EXPLAINED_PARTIAL = (
    "This printed row reaches no line of the template, and its figures account for most of this "
    "difference in both periods; the remainder shown is not explained by it. Map it to a line this "
    "total is built from and the total is computed again.")
_REMAPPED_INPUT_NOTE = (
    "A row this relation uses has been re-mapped since it was evaluated. The relation is "
    "re-evaluated on the next extraction.")
# The same two caveats on a relation evaluated from the figures as they now stand
# (`_structural_for_run`): the card already carries the edit, so it says that instead.
_EDITED_INPUT_LIVE = ("A figure this relation uses has been edited. The relation is evaluated "
                      "with the edited figure.")
_REMAPPED_INPUT_LIVE = ("A row this relation uses has been re-mapped. The relation is evaluated "
                        "with the row on its new line.")
_GUARD_FIX_LIVE = ("The rulebook declares this must hold, and it does not for the lines listed. "
                   "Check each one against the document; the guard is evaluated again when a "
                   "figure is corrected.")
_TR.update({
    _EDITED_INPUT_LIVE:
        {"zh": "该关系所用的某个数字已被修改。该关系按修改后的数字评估。",
         "ar": "عُدِّل رقم تستخدمه هذه العلاقة. تُقيَّم العلاقة بالرقم المعدَّل.",
         "fr": "Un montant utilisé par cette relation a été modifié. La relation est évaluée avec le montant modifié."},
    _REMAPPED_INPUT_LIVE:
        {"zh": "该关系所用的某一行已被重新映射。该关系按该行的新项目评估。",
         "ar": "أُعيد ربط سطر تستخدمه هذه العلاقة. تُقيَّم العلاقة والسطر في بنده الجديد.",
         "fr": "Une ligne utilisée par cette relation a été réattribuée. La relation est évaluée avec la ligne sur son nouveau poste."},
    _GUARD_FIX_LIVE:
        {"zh": "规则手册要求此条件必须成立，但所列各行并不满足。请逐行与文档核对；更正数字后该守卫检查会重新评估。",
         "ar": "يقرر كتاب القواعد أن هذا الشرط يجب أن يتحقق، ولم يتحقق للسطور المذكورة. راجع كل سطر مقابل المستند؛ ويُعاد تقييم الشرط عند تصحيح أي رقم.",
         "fr": "Le référentiel exige que cette condition soit vérifiée ; elle ne l'est pas pour les lignes listées. Vérifiez chacune dans le document ; le garde-fou est réévalué dès qu'un montant est corrigé."},
    # The figures an acceptance on a relation served as stored is also pinned to.
    "Figures now on the lines it uses":
        {"zh": "其所用各行的当前数字", "ar": "الأرقام الحالية على السطور التي تستخدمها",
         "fr": "Montants actuels des lignes utilisées"},
    _EXPLAINED_CLOSES:
        {"zh": "这一印刷行未进入模板的任何项目，而它的数值在两个期间都完整解释了这一差额。将其映射到构成该合计的某一项目后，合计会重新计算。",
         "ar": "هذا السطر المطبوع لا يصل إلى أي بند في القالب، وتفسّر أرقامه هذا الفرق بالكامل في الفترتين. اربطه ببند يتكوّن منه هذا الإجمالي فيُعاد حساب الإجمالي.",
         "fr": "Cette ligne imprimée n'atteint aucun poste du modèle, et ses montants expliquent la totalité de cet écart sur les deux périodes. Rattachez-la à un poste qui compose ce total, et le total est recalculé."},
    _EXPLAINED_PARTIAL:
        {"zh": "这一印刷行未进入模板的任何项目，它的数值在两个期间都解释了这一差额的大部分；所示余额不能由它解释。将其映射到构成该合计的某一项目后，合计会重新计算。",
         "ar": "هذا السطر المطبوع لا يصل إلى أي بند في القالب، وتفسّر أرقامه معظم هذا الفرق في الفترتين؛ أما المتبقي المعروض فلا يفسّره. اربطه ببند يتكوّن منه هذا الإجمالي فيُعاد حساب الإجمالي.",
         "fr": "Cette ligne imprimée n'atteint aucun poste du modèle, et ses montants expliquent l'essentiel de cet écart sur les deux périodes ; le reliquat indiqué ne s'explique pas par elle. Rattachez-la à un poste qui compose ce total, et le total est recalculé."},
    _REMAPPED_INPUT_NOTE:
        {"zh": "该关系所用的某一行在其评估之后被重新映射过。该关系将在下一次提取时重新评估。",
         "ar": "أُعيد ربط سطر تستخدمه هذه العلاقة بعد تقييمها. يُعاد تقييم العلاقة في الاستخراج التالي.",
         "fr": "Une ligne utilisée par cette relation a été réattribuée depuis son évaluation. La relation sera réévaluée lors de la prochaine extraction."},
})


# A failed rulebook guard, and the one state in which the queue refuses to answer. Both are card
# vocabulary, so both belong here: an untranslated string on a review card is a zh/ar/fr reader
# being shown English, which is how several of the live check labels were reaching them before.
_TR.update({
    "Rulebook guard failed": {"zh": "规则手册的守卫检查未通过",
                              "ar": "فشل شرط في كتاب القواعد",
                              "fr": "Garde-fou du référentiel en échec"},
    "Rule": {"zh": "规则", "ar": "القاعدة", "fr": "Règle"},
    "Lines in violation": {"zh": "违反规则的行", "ar": "السطور المخالفة",
                           "fr": "Lignes en infraction"},
    # The unmapped card's own subject matter. "Mapped to" carries the concept when the row DID map to
    # one the template does not declare — the two ways into that one category — and the em-dash
    # sentence when nothing claimed the caption at all.
    # THE CARDS' SHARED CHROME AND THE TWO OLDEST CARDS' PROSE, which had no entries at all: the
    # balance card's title and fix, the calculated card's title, fix and both calc labels, the
    # severity every accounting card prints, and the accounting chip. Requirement 21 is input=output
    # parity, and the queue's most prominent card was served in English under a Chinese, Arabic or
    # French heading. Found by sweeping every string the route actually serves against this table
    # (tests/test_review_locales.py does that sweep now, so it cannot silently regrow).
    "Check failed": {"zh": "校验未通过", "ar": "فشل الفحص", "fr": "Contrôle en échec"},
    "Checks": {"zh": "校验", "ar": "الفحوص", "fr": "Contrôles"},
    "Balance sheet does not balance": {
        "zh": "资产负债表不平衡", "ar": "الميزانية العمومية غير متوازنة",
        "fr": "Le bilan n'est pas équilibré"},
    "Assets do not equal equity plus liabilities. Check the extracted totals and their components "
    "against the document.": {
        "zh": "资产总额不等于权益与负债之和。请对照原文核对提取的合计及其组成项目。",
        "ar": "الأصول لا تساوي حقوق الملكية زائد الالتزامات. راجع المجاميع المستخرجة ومكوّناتها "
              "مقابل المستند.",
        "fr": "L'actif n'égale pas les capitaux propres plus le passif. Vérifiez les totaux "
              "extraits et leurs composantes par rapport au document."},
    "Printed subtotal differs from its components": {
        "zh": "列示小计与其组成项目不符", "ar": "المجموع الفرعي المطبوع يخالف مكوّناته",
        "fr": "Le sous-total imprimé diffère de ses composantes"},
    "The face shows the computed figure. The document printed a different one, so a component is "
    "mis-mapped, missing, or double-counted — check the components below against the page.": {
        "zh": "报表表面显示的是计算值。文件列示的数字与之不同，说明某个组成项目映射错误、缺失或被重复计算——"
              "请对照原页核对下列组成项目。",
        "ar": "يعرض وجه القائمة الرقم المحسوب، وقد طبع المستند رقمًا مختلفًا: أي أن أحد المكوّنات "
              "مُطابَق خطأً أو مفقود أو محتسب مرتين — راجع المكوّنات أدناه مقابل الصفحة.",
        "fr": "L'état affiche le chiffre calculé. Le document en a imprimé un autre : une "
              "composante est mal rattachée, manquante ou comptée deux fois — vérifiez les "
              "composantes ci-dessous par rapport à la page."},
    "Printed in the document": {"zh": "文件列示值", "ar": "المطبوع في المستند",
                                "fr": "Imprimé dans le document"},
    "Computed from components": {"zh": "由组成项目计算", "ar": "محسوب من المكوّنات",
                                 "fr": "Calculé à partir des composantes"},
    # The containment card: a printed combined total the lines that replaced it do not account for.
    "Printed total does not match the lines that replaced it": {
        "zh": "列示合计与替代其的行不一致",
        "ar": "الإجمالي المطبوع لا يطابق السطور التي حلّت محلّه",
        "fr": "Le total imprimé ne correspond pas aux lignes qui l'ont remplacé"},
    "Sum of the lines that replaced it": {
        "zh": "替代其的各行合计", "ar": "مجموع السطور التي حلّت محلّه",
        "fr": "Somme des lignes qui l'ont remplacé"},
    "Not on any line": {"zh": "未计入任何行", "ar": "غير مدرج في أي سطر",
                        "fr": "Sur aucune ligne"},
    "This caption was printed as a combined total and its components are on the face as well, so "
    "the combined line was removed to stop the section counting the money twice. The components do "
    "not add up to it, so the difference is on no line: a component is missing from the extraction, "
    "or this caption is not their total. Check the page.": {
        "zh": "该标签以合计形式列示，而其组成项目也出现在报表表面，因此已移除该合计行，以避免该分部重复计算金额。"
              "各组成项目之和与该合计不符，故差额未计入任何行：可能是提取时遗漏了某个组成项目，或该标签并非"
              "这些项目的合计。请核对原页。",
        "ar": "طُبع هذا العنوان كإجمالي مجمَّع، ومكوّناته مدرجة على وجه القائمة أيضًا، فحُذف السطر المجمَّع "
              "لمنع احتساب المبلغ مرتين في هذا القسم. ومجموع المكوّنات لا يساوي هذا الإجمالي، فالفرق غير "
              "مدرج في أي سطر: إمّا أن مكوّنًا لم يُستخرج، أو أن هذا العنوان ليس إجماليها. راجع الصفحة.",
        "fr": "Ce libellé était imprimé comme un total combiné et ses composantes figurent aussi sur "
              "l'état : la ligne combinée a donc été retirée pour éviter que la section ne compte le "
              "montant deux fois. Les composantes n'en font pas la somme, si bien que l'écart ne "
              "figure sur aucune ligne : soit une composante manque à l'extraction, soit ce libellé "
              "n'est pas leur total. Vérifiez la page."},
    "Source label": {"zh": "原始标签", "ar": "التسمية الأصلية", "fr": "Libellé source"},
    "Mapped to": {"zh": "映射到", "ar": "مطابق إلى", "fr": "Rattaché à"},
    "— (no confident match)": {"zh": "—（无可信匹配）", "ar": "— (لا تطابق موثوق)",
                               "fr": "— (aucune correspondance fiable)"},
    "Face lines that do not tie": {"zh": "未勾稽的报表行数", "ar": "سطور القوائم غير المطابَقة",
                                   "fr": "Lignes non rapprochées"},
    "Method": {"zh": "匹配方式", "ar": "طريقة المطابقة", "fr": "Méthode"},
    "Confidence": {"zh": "置信度", "ar": "درجة الثقة", "fr": "Confiance"},
    "Confidence band": {"zh": "置信度区间", "ar": "نطاق درجة الثقة",
                        "fr": "Plage de confiance"},
    # The note-tie card's at-a-glance magnitude. Translated here rather than left to fall back to
    # English, for the reason the guard vocabulary above is: an untranslated card string is a
    # zh/ar/fr reader shown English on the figure the card is titled after.
    "Total break across the untied face lines":
        {"zh": "未勾稽的报表行合计差额（取绝对值）",
         "ar": "إجمالي الفروق على السطور غير المطابَقة (بالقيمة المطلقة)",
         "fr": "Écart total sur les lignes non rapprochées (en valeur absolue)"},
    "Violations": {"zh": "违反项数量", "ar": "عدد المخالفات", "fr": "Infractions"},
    "The rulebook declares this must hold, and it does not for the lines listed. Check each one "
    "against the document; the guard is re-evaluated on the next extraction.":
        {"zh": "规则手册要求此条件必须成立，但所列各行并不满足。请逐行与文档核对；该守卫检查将在下次提取时重新评估。",
         "ar": "يقرر كتاب القواعد أن هذا الشرط يجب أن يتحقق، ولم يتحقق للسطور المذكورة. راجع كل سطر مقابل المستند؛ ويُعاد تقييم الشرط في الاستخراج التالي.",
         "fr": "Le référentiel exige que cette condition soit vérifiée ; elle ne l'est pas pour les lignes listées. Vérifiez chacune dans le document ; le garde-fou est réévalué à la prochaine extraction."},
    "findings here share one identity but printed different figures, so the queue cannot tell "
    "them apart. None of them can be accepted until the extraction distinguishes them.":
        {"zh": "个问题共用同一标识，但打印的数字不同，因此队列无法区分它们。在提取能够区分它们之前，均不可被接受。",
         "ar": "ملاحظات هنا تتشارك هوية واحدة لكنها طبعت أرقامًا مختلفة، فلا يمكن للقائمة التمييز بينها. لا يمكن قبول أي منها حتى يميّزها الاستخراج.",
         "fr": "anomalies partagent ici une même identité mais affichent des montants différents : la file ne peut pas les distinguer. Aucune ne peut être acceptée avant que l'extraction ne les sépare."},
    "A recorded acceptance for this identity is being withheld: it cannot be matched to one of "
    "these findings, and attributing it to the wrong one would put a name against figures nobody "
    "examined.":
        {"zh": "针对该标识已记录的一项接受意见被暂缓采用：它无法与其中某一个问题对应，若归属错误，便会把某人的名字记在无人核对过的数字上。",
         "ar": "قبولٌ مسجَّل لهذه الهوية مُعلَّق: لا يمكن مطابقته بإحدى هذه الملاحظات، ونسبته إلى الملاحظة الخطأ يضع اسمًا أمام أرقام لم يفحصها أحد.",
         "fr": "Une acceptation enregistrée pour cette identité est suspendue : elle ne peut être rattachée à l'une de ces anomalies, et l'attribuer à la mauvaise apposerait un nom sur des montants que personne n'a examinés."},
})


# The off-template finding: a mapped row whose concept the run's own template does not put on any
# statement. The statement grid no longer shows such a row (see `_build_statement`), so the card is
# the ONLY place its figure appears — an untranslated string here is a zh/ar/fr reader given English
# on the one card standing between a real extracted figure and silence.
#
# "Mapped, but not on any statement in this template" is reused verbatim from the deleted
# Additional-items view rather than re-worded: it is the same claim about the same row, already
# carried in all four locales, and a second wording would be a second name for one condition.
_TR.update({
    "Off template": {"zh": "不在模板中", "ar": "خارج القالب", "fr": "Hors modèle"},
    # Why a statement is serving no rows — see `_statement_refusal`. Translated because this sentence
    # replaces the grid, so an English-only version is a zh/ar/fr reader given a blank spread and no
    # readable reason for it.
    "This run's template declares no statement of this type, so none is shown. Extracted figures "
    "that reach no statement are reported in the review queue; re-extract against a template that "
    "declares it to see it here.":
        {"zh": "本次运行所用模板未声明此类报表，因此不予显示。未进入任何报表的已提取数字会在复核队列中列出；如需在此查看，请使用声明了该报表的模板重新提取。",
         "ar": "لا يعلن قالب هذا التشغيل أي قائمة من هذا النوع، لذا لا تُعرض. الأرقام المستخرجة التي لا تصل إلى أي قائمة تُدرج في قائمة المراجعة؛ أعِد الاستخراج مقابل قالب يعلنها لعرضها هنا.",
         "fr": "Le modèle de cette exécution ne déclare aucun état de ce type : aucun n'est affiché. Les montants extraits qui n'atteignent aucun état sont signalés dans la file de revue ; relancez l'extraction sur un modèle qui le déclare pour le voir ici."},
    "This run's template declares this statement but no line items under it, so there is nothing to "
    "render. Fix the template and re-extract; the figures themselves are unaffected.":
        {"zh": "本次运行所用模板声明了该报表，但其下没有任何项目，因此无内容可显示。请修正模板后重新提取；已提取的数字本身不受影响。",
         "ar": "يعلن قالب هذا التشغيل هذه القائمة لكن دون أي بنود تحتها، فلا يوجد ما يُعرض. أصلِح القالب وأعِد الاستخراج؛ الأرقام نفسها غير متأثرة.",
         "fr": "Le modèle de cette exécution déclare cet état mais aucun poste en dessous : il n'y a rien à afficher. Corrigez le modèle et relancez l'extraction ; les montants eux-mêmes ne sont pas affectés."},
    "No figures were extracted for this statement on this basis. Check the page scope, or the other "
    "basis.":
        {"zh": "本报表在此基础下未提取到任何数字。请检查页面范围，或改用另一基础。",
         "ar": "لم تُستخرج أي أرقام لهذه القائمة على هذا الأساس. راجع نطاق الصفحات، أو الأساس الآخر.",
         "fr": "Aucun montant n'a été extrait pour cet état sur cette base. Vérifiez la portée des pages, ou l'autre base."},
    "Line mapped off the template": {"zh": "映射到模板之外的行",
                                     "ar": "سطر مُعيَّن خارج القالب",
                                     "fr": "Ligne rattachée hors du modèle"},
    "Not on this template": {"zh": "不在此模板中", "ar": "ليس في هذا القالب",
                             "fr": "Absent de ce modèle"},
    "This figure was mapped to a concept the run's template does not put on any statement, so it "
    "appears on no spread. Re-map it to a template line item, or un-map it to record that it "
    "belongs on none — or re-extract against the current template, which may already declare it.":
        {"zh": "该数值被映射到本次运行所用模板未列入任何报表的概念，因此不会出现在任何报表上。请将其重新映射到某个模板项目，或取消映射以记录它不属于任何项目——也可以按当前模板重新提取，当前模板可能已经声明了它。",
         "ar": "عُيِّن هذا الرقم إلى مفهوم لا يضعه قالب هذا التشغيل في أي قائمة، فلا يظهر في أي جدول. أعِد تعيينه إلى بند من القالب، أو ألغِ تعيينه لتسجيل أنه لا ينتمي إلى أي بند — أو أعِد الاستخراج مقابل القالب الحالي، فقد يكون يعلنه بالفعل.",
         "fr": "Ce montant a été rattaché à un concept que le modèle de cette exécution ne place sur aucun état : il n'apparaît sur aucun tableau. Réattribuez-le à un poste du modèle, ou dé-rattachez-le pour enregistrer qu'il n'appartient à aucun — ou relancez l'extraction sur le modèle courant, qui le déclare peut-être déjà."},
})

# The reviewer's checks (R2): a pass reached on assumed zeros, rows swept into an Others line, and
# two readings of one figure that disagree. Every sentence the cards and the coverage band serve.
_TR.update({
    "Assumed zero": {"zh": "按零计", "ar": "افتُرض صفرًا", "fr": "Supposé nul"},
    "Rows swept into an Others line": {"zh": "归入“其他”项的行", "ar": "صفوف أُدرجت في بند «أخرى»",
                                       "fr": "Lignes versées dans un poste « Autres »"},
    "Swept": {"zh": "已归入其他", "ar": "أُدرج في «أخرى»", "fr": "Versée en Autres"},
    "Others line": {"zh": "“其他”项", "ar": "بند «أخرى»", "fr": "Poste « Autres »"},
    "Rows swept here": {"zh": "归入此项的行数", "ar": "الصفوف المدرجة هنا", "fr": "Lignes versées ici"},
    "These printed rows matched no line of their own, so they were placed in this Others line. "
    "Move each row that has a proper line to it; a row that really is an other item can stay.":
        {"zh": "这些列报的行没有匹配到各自的项目，因此被归入此“其他”项。请把有对应项目的行移到该项目；确属其他项的行可以保留。",
         "ar": "لم تطابق هذه الصفوف المطبوعة أي بند خاص بها، فأُدرجت في بند «أخرى» هذا. انقل كل صف له بند مناسب إليه؛ ويمكن إبقاء الصف الذي هو فعلًا بند آخر.",
         "fr": "Ces lignes imprimées ne correspondaient à aucun poste propre : elles ont été versées dans ce poste « Autres ». Déplacez chaque ligne qui a son poste vers celui-ci ; une ligne qui relève vraiment des autres éléments peut rester."},
    "Swept into Others": {"zh": "归入其他", "ar": "أُدرجت في «أخرى»", "fr": "Versées en Autres"},
    "Readings disagree": {"zh": "读数不一致", "ar": "قراءات متعارضة", "fr": "Lectures divergentes"},
    "Two readings disagree": {"zh": "两种读数不一致", "ar": "قراءتان متعارضتان",
                              "fr": "Deux lectures divergent"},
    "To check": {"zh": "待核对", "ar": "للتحقق", "fr": "À vérifier"},
    "The model's figure, on the line": {"zh": "模型的数值（现列于该项）",
                                        "ar": "رقم النموذج، المعروض في البند",
                                        "fr": "Montant du modèle, retenu sur la ligne"},
    "Read on": {"zh": "读取自", "ar": "قُرئ في", "fr": "Lu en"},
    "The configured note reading": {"zh": "按配置读取的附注数值", "ar": "قراءة الإيضاح المهيأة",
                                    "fr": "Lecture de la note configurée"},
    "not recorded": {"zh": "未记录", "ar": "غير مسجل", "fr": "non enregistré"},
    "The model's answer and the note this line's configuration reads give different figures, and "
    "the model's is on the line. Check both against the document; if the note's figure is right, "
    "correct the line in the Workspace.":
        {"zh": "模型的回答与该项配置所读取的附注给出了不同的数值，现列于该项的是模型的数值。请对照文件核对两者；如附注的数值正确，请在工作区更正该项。",
         "ar": "يعطي جواب النموذج والإيضاح الذي تقرؤه تهيئة هذا البند رقمين مختلفين، والمعروض في البند هو رقم النموذج. تحقق من الاثنين مقابل المستند؛ وإن كان رقم الإيضاح هو الصحيح فصحّح البند في مساحة العمل.",
         "fr": "La réponse du modèle et la note que lit la configuration de cette ligne donnent des montants différents, et c'est celui du modèle qui figure sur la ligne. Vérifiez les deux dans le document ; si le montant de la note est le bon, corrigez la ligne dans l'espace de travail."},
    "The model replaced a printed figure": {"zh": "模型替换了列报的数值",
                                            "ar": "استبدل النموذج رقمًا مطبوعًا",
                                            "fr": "Le modèle a remplacé un montant imprimé"},
    "Printed on the face": {"zh": "报表正表列报", "ar": "المطبوع في متن القائمة",
                            "fr": "Imprimé sur l'état"},
    "The model replaced it with": {"zh": "模型替换为", "ar": "استبدله النموذج بـ",
                                   "fr": "Remplacé par le modèle par"},
    "On the line now": {"zh": "该项现值", "ar": "المعروض في البند الآن", "fr": "Sur la ligne à présent"},
    "The model cited a note figure in place of the figure printed on the face for this line. "
    "Check both against the document; if the printed figure is right, correct the line in the "
    "Workspace.":
        {"zh": "模型引用了附注中的数值，替代了该项在报表正表上列报的数值。请对照文件核对两者；如列报的数值正确，请在工作区更正该项。",
         "ar": "استشهد النموذج برقم من الإيضاح بدلًا من الرقم المطبوع في متن القائمة لهذا البند. تحقق من الاثنين مقابل المستند؛ وإن كان الرقم المطبوع هو الصحيح فصحّح البند في مساحة العمل.",
         "fr": "Le modèle a cité un montant de note à la place du montant imprimé sur l'état pour cette ligne. Vérifiez les deux dans le document ; si le montant imprimé est le bon, corrigez la ligne dans l'espace de travail."},
})

def _t(s: str, locale: str) -> str:
    if not s or locale == "en":
        return s
    return _TR.get(s, {}).get(locale, s)


def _tag_for(fmt: str) -> str:
    return {"image": "Scanned", "pdf": "Native", "xlsx": "Native"}.get(fmt, "Native")


def _human_size(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(1, n // 1024)} KB"


def _to_source_doc(row) -> dict:
    """Map a stored Document to the frontend SourceDoc shape used by the Upload list."""
    name = row.filename or "document"
    ext = (name.rsplit(".", 1)[-1] if "." in name else row.fmt or "").upper()[:4]
    return {
        "id": row.id,
        "name": name,
        "ext": ext or "DOC",
        "meta": f"{row.page_count} pages · {_human_size(row.byte_size)}",
        "tag": _tag_for(row.fmt),
    }


@router.get("")
def list_documents(session: Session = Depends(db),
                   principal: Principal = Depends(current_principal)) -> dict:
    """Real uploaded documents, most recent first (Upload screen list). Scoped to the
    caller's own uploads; reviewers/admins see the whole queue."""
    from app.db.models import Document

    q = select(Document).order_by(Document.created_at.desc())
    if principal.role not in _ELEVATED:
        q = q.where((Document.owner == principal.username) | (Document.owner == ""))
    rows = session.execute(q).scalars().all()
    return {"documents": [_to_source_doc(r) for r in rows]}


@router.post("", status_code=201, dependencies=[Depends(require(Permission.DOCUMENTS_MANAGE))])
async def upload_document(
    file: UploadFile = File(...),
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
    principal: Principal = Depends(current_principal),
) -> dict:
    from app.db.models import Document

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    digest = content_hash(data)
    # Dedup against the caller's OWN prior upload of the same bytes (reviewers/admins may
    # also reuse an existing accessible copy rather than creating a duplicate).
    existing = session.execute(
        select(Document).where(Document.content_hash == digest)
        .where((Document.owner == principal.username) if principal.role not in _ELEVATED else True)
    ).scalars().first()
    if existing is not None and _can_access(existing, principal):
        return {"id": existing.id, "status": existing.status,
                "content_hash": digest, "duplicate_of": existing.id,
                "page_count": existing.page_count,
                "integrity_report": existing.integrity_report}

    doc_model, _ctx = analyze_document(data, filename=file.filename or "")
    object_key = store.put_bytes(data)

    pages_json = [p.model_dump(mode="json") for p in doc_model.pages]
    row = Document(
        owner=principal.username,
        filename=file.filename or "",
        content_hash=digest,
        byte_size=len(data),
        fmt=doc_model.fmt.value,
        object_key=object_key,
        status="integrity_checked",
        locale=doc_model.locale,
        page_count=len(doc_model.pages),
        integrity_report=doc_model.integrity.model_dump(mode="json") if doc_model.integrity else None,
        # Persist the classified pages so Page Scope / scope editing reuse them (no recompute).
        pages=pages_json,
    )
    session.add(row)
    session.commit()

    return {
        "id": row.id,
        "status": row.status,
        "content_hash": digest,
        "duplicate_of": None,
        "format": row.fmt,
        "locale": row.locale,
        "page_count": row.page_count,
        "pages": [p.model_dump(mode="json") for p in doc_model.pages],
        "integrity_report": row.integrity_report,
    }


@router.delete("/{document_id}", status_code=204,
               dependencies=[Depends(require(Permission.DOCUMENTS_MANAGE))])
def delete_document(
    doc=Depends(authorized_document),
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
) -> Response:
    """Delete a document the caller owns (admins may delete any), along with its extraction
    runs. The stored blob is content-addressed and de-duplicated, so it's only removed when
    no other document still references it."""
    from app.db.models import Document, ExtractionRun, ReviewJudgement

    object_key = doc.object_key
    session.execute(sql_delete(ExtractionRun).where(ExtractionRun.document_id == doc.id))
    # Children before the parent: both tables carry a FK to documents.id, and SQLite tolerates
    # the wrong order while Postgres raises on it — so a deployment on the real database would
    # 500 on every delete of a reviewed document if this ran after session.delete(doc).
    session.execute(sql_delete(ReviewJudgement).where(ReviewJudgement.document_id == doc.id))
    session.delete(doc)
    session.commit()

    shared = session.execute(
        select(Document.id).where(Document.object_key == object_key).limit(1)
    ).first()
    if not shared:
        store.delete(object_key)
    return Response(status_code=204)


_CHECK_TITLES = {
    "UNKNOWN_FORMAT": "Unrecognized file format",
    "CORRUPT": "File appears corrupt",
    "PASSWORD_PROTECTED": "Password-protected document",
    "ENCRYPTED": "Encrypted document",
    "MIXED_SCAN": "Mixed scanned and native pages",
    "ROTATED_PAGE": "Rotated page",
    "INCONSISTENT_DIMENSIONS": "Inconsistent page dimensions",
    "HIDDEN_SHEET": "Hidden worksheet",
    "NO_PAGES": "No pages found",
    "BLANK_PAGE": "Blank page",
}
# Map pipeline severities → the frontend's issue severity + score penalty.
_SEV = {
    "blocker": ("low", 35), "error": ("low", 25),
    "warning": ("warn", 8), "info": ("ok", 2),
}


def _pct_label(ratio: float) -> str:
    """Percent label that never reads a contradictory '0%' for a non-zero ratio."""
    pct = round(ratio * 100)
    if ratio > 0 and pct == 0:
        return "<1%"
    return f"{pct}%"


def _serialize_document_integrity(row, locale: str = "en") -> dict:
    """Map a stored IntegrityReport (per uploaded document) into the IntegrityResponse the
    Document Integrity screen renders — so a real uploaded file surfaces its own pre-flight
    results, not the demo project's. Localized to `locale` for the fixed vocabulary."""
    def L(s: str) -> str:
        return _t(s, locale)

    report = row.integrity_report
    # No stored report → the file was never actually checked. Do NOT fabricate an all-clear;
    # surface an explicit "not analyzed" state so an unchecked file is never shown as clean.
    if not report:
        return {
            "score": 0, "grade": L("Not analyzed"),
            "summary": L("No integrity report is available for this document. Re-upload to run the pre-flight checks."),
            "stats": [
                {"label": L("Pages"), "value": str(row.page_count or 0), "sub": L("detected"), "tone": "neutral"},
                {"label": L("Document type"), "value": L("Unknown"), "sub": L("native vs scanned"), "tone": "warn"},
                {"label": L("Scanned pages"), "value": "—", "sub": L("need OCR"), "tone": "neutral"},
                {"label": L("Issues"), "value": "—", "sub": L("not checked"), "tone": "warn"},
            ],
            "issues": [{"title": L("Integrity not available"),
                        "detail": L("This document has no stored pre-flight report."),
                        "pages": "All", "note": "UNKNOWN", "status": L("Not analyzed"), "severity": "warn"}],
        }

    findings = report.get("findings", []) or []
    # The folios captured at upload (ingest -> classify runs before this is ever served), so an
    # integrity finding cites the page by the number printed on it like every other citation does.
    folios = {(pg.get("index", 0) or 0): pg.get("printed_page")
              for pg in (row.pages or []) if isinstance(pg, dict)}
    page_count = report.get("page_count", row.page_count or 0)
    scanned_ratio = float(report.get("scanned_page_ratio", 0.0) or 0.0)

    score = 100
    has_blocker = False
    issues = []
    for f in findings:
        sev = str(f.get("severity", "info"))
        fe_sev, penalty = _SEV.get(sev, ("ok", 2))
        score -= penalty
        # Only BLOCKER gates extraction — matches IntegrityReport.has_blockers and the
        # pipeline's gating semantics (ERROR/WARNING annotate but never halt the run).
        blocking = sev == "blocker"
        has_blocker = has_blocker or blocking
        pidx = f.get("page_index")
        title = _CHECK_TITLES.get(f.get("check_id", ""), str(f.get("check_id", "Issue")).replace("_", " ").title())
        issues.append({
            "title": L(title),
            "detail": f.get("message", ""),
            "pages": (f"p.{folios.get(pidx) or pidx + 1}"
                      if isinstance(pidx, int) else "All"),
            "note": sev.upper(),
            "status": L("Blocking") if blocking else L("Advisory"),
            "severity": fe_sev,
        })
    score = max(0, min(100, score))

    if has_blocker:
        grade, summary = "Blocked", "Resolve the blocking issues before extracting."
    elif score >= 90:
        grade, summary = "Ready to extract", "No material issues detected."
    elif score >= 70:
        grade, summary = "Minor issues", "Proceed with caution — review the flagged items."
    else:
        grade, summary = "Needs attention", "Several issues detected — review before extracting."

    kind = "Native" if scanned_ratio == 0 else "Scanned" if scanned_ratio >= 0.99 else "Mixed"
    stats = [
        {"label": L("Pages"), "value": str(page_count), "sub": L("detected"), "tone": "neutral"},
        {"label": L("Document type"), "value": L(kind), "sub": L("native vs scanned"),
         "tone": "ok" if kind == "Native" else "warn"},
        {"label": L("Scanned pages"), "value": _pct_label(scanned_ratio),
         "sub": L("need OCR"), "tone": "warn" if scanned_ratio > 0 else "ok"},
        {"label": L("Issues"), "value": str(len(findings)), "sub": L("found"),
         "tone": "warn" if findings else "ok"},
    ]
    if not issues:
        issues = [{"title": L("No issues detected"), "detail": L("The document passed all integrity checks."),
                   "pages": "All", "note": "OK", "status": L("Passed"), "severity": "ok"}]
    return {"score": score, "grade": L(grade), "summary": L(summary), "stats": stats, "issues": issues}


@router.get("/{document_id}/integrity", dependencies=[Depends(authorized_document)])
def get_document_integrity(document_id: str, locale: str = Depends(output_locale),
                           session: Session = Depends(db)) -> dict:
    """Real pre-flight integrity for one uploaded document (drives the Document Integrity
    screen when working a real file, rather than the demo project)."""
    from app.db.models import Document

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _serialize_document_integrity(row, locale)


# A disclosure that also has a FIGURE on the run's rows, and the concept carrying it.
#
# The disclosure catalogue is a presence scan — label, page, snippet — and that is all the Analysis
# screen could ever show: "Contingent liabilities · p.197 · <snippet>", with the amount nowhere on
# the screen even though the run had bound one. A reader was told the disclosure EXISTS while the
# figure sat in a row they were not looking at.
#
# READ OFF THE RUN'S OWN ROWS, deliberately, rather than from a new field on the stored result: the
# figure is already there, so nothing about what extraction WRITES changes, and the export sheets
# that consume `result` see the identical shape they did before. Only this endpoint's response
# gains the two keys. Those rows are now filled by the configuration binding the concept to a note
# source — no derivation computes the amount any more — so the amount appears when the
# configuration finds it and the disclosure stands on its presence and prose alone when it does
# not. That is the same contract this code already had: an absent amount is left absent.
_QUANTIFIED_DISCLOSURE = {"contingent_liabilities": "notes__contingent_liabilities"}


def _with_quantified_amounts(disclosures: list[dict], rows: list[dict]) -> list[dict]:
    """`disclosures` with `amount`/`currency` added wherever the pipeline computed a figure.

    The amount beside the explanation is the amount of the period the explanation describes:
    `contingent_liabilities.disclosure_explanation` names it in `basis_period` — consolidated
    current, or standalone current on a filing that prints only the company's statements — and an
    entry that names none is read on consolidated current, as the presence scan is. Only a value
    that is genuinely numeric — a concept left empty because the rulebook forbids inferring a zero
    from silence must stay empty here too, not become a confident 0.
    """
    out: list[dict] = []
    for d in disclosures:
        key = _QUANTIFIED_DISCLOSURE.get(str(d.get("key") or ""))
        amount = currency = None
        basis, _, period = str(d.get("basis_period") or "consolidated:current").partition(":")
        if key:
            for r in rows:
                if r.get("canonical_key") != key:
                    continue
                for v in r.get("values") or []:
                    if (v.get("basis") == basis
                            and (v.get("period_label") or "") == period
                            and v.get("value") not in (None, "")):
                        try:
                            Decimal(str(v["value"]))       # numeric, not a "Yes"/"No" leftover
                        except (InvalidOperation, ValueError):
                            continue
                        amount, currency = str(v["value"]), v.get("currency")
                        break
                if amount is not None:
                    break
        out.append({**d, "amount": amount, "currency": currency})
    return out


def _latest_run(session: Session, document_id: str):
    """Most recent extraction run for a document, or None if it hasn't been extracted."""
    from app.db.models import ExtractionRun

    return session.execute(
        select(ExtractionRun)
        .where(ExtractionRun.document_id == document_id)
        .order_by(ExtractionRun.created_at.desc())
    ).scalars().first()


def _run_by_id(session: Session, document_id: str, run_id: str):
    """One run, scoped to the document it was launched against — a run id from another document
    (or a stale/deleted one) answers None rather than serving a spread under the wrong filing's
    name, the same ownership rule ``authorized_document`` applies at the document level."""
    from app.db.models import ExtractionRun

    return session.execute(
        select(ExtractionRun)
        .where(ExtractionRun.document_id == document_id, ExtractionRun.id == run_id)
    ).scalars().first()


def _run_for_read(session: Session, document_id: str, run_id: str | None):
    """The run a READ is about: one named historical run, else the latest.

    Every panel of the workspace resolves it through here, so a caller viewing run #3 cannot be
    served run #3's statement beside the latest run's notes — a mixed spread that reads as one
    extraction and is not. Writes deliberately do NOT use it: a historical run records what was
    extracted then, and editing it would rewrite that record rather than correct today's figure.

    A `run_id` that does not resolve is a 404 rather than a fall-back to the latest run. Falling
    back would serve one extraction under another run's name with nothing in the response saying
    so, and a reader comparing two runs would have no way to tell they were shown the same one.
    An ABSENT `run_id` still answers None when the document has never been extracted, which is
    the caller's own empty-state to render rather than an error.
    """
    if run_id:
        run = _run_by_id(session, document_id, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found for this document")
        return run
    return _latest_run(session, document_id)


def _served_rows(run) -> list[dict]:
    """The run's rows as every reader serves them: each stored manual formula evaluated again
    against the lines it names as they now stand (``services.formula.reevaluate``), so a formula
    line follows an edit, a revert or a remap of a line it references. The stored rows are not
    written."""
    from app.services.formula import reevaluate

    return reevaluate(list(((run.result if run is not None else None) or {}).get("rows") or []))


def _run_template_id(run) -> str | None:
    """Which template version a run was launched against — ONE spelling of the answer.

    The id is written in two places when the run is created (the ``template_version_id`` column
    and ``options["template_version_id"]``, routes/extractions.py), and either can be the only one
    populated: a run built straight from ``options`` (as several fixtures and callers do) leaves
    the column None. Answering the question in two places meant ``_coverage_block`` read the
    column while the check builders read the option, so one response served template-derived
    findings above a band stating no template was attached — the exact misread the band exists to
    prevent, inside a single payload.
    """
    return run.template_version_id or (run.options or {}).get("template_version_id")


def _run_line_item_version_id(run) -> str | None:
    """Which CONFIGURATION a run was launched against — the same two-places problem as the template.

    Line items is the single configuration engine; there is no second, ontology-shaped answer to
    this question any more. The pin was ``ontology_version_id`` and is now
    ``line_item_version_id``: written to the column AND to ``options["line_item_version_id"]`` when
    a run is created, and a run built straight from options leaves the column None. Answered here so
    the idempotency check in ``start_extraction`` compares the same thing a reader of the run would
    see: a run whose column is empty and whose option names the configuration is not a run against
    NO configuration, and treating it as one would start a duplicate pipeline every time.
    """
    return run.line_item_version_id or (run.options or {}).get("line_item_version_id")


# TEMPORARY BOOT SHIM. ``routes/extractions.py`` imports this name at module scope, so deleting it
# here would stop the app importing at all before that route's own swap lands. It is the same
# function under its old spelling and nothing user-facing reads it — delete the alias with the last
# ``_run_ontology_id`` reference in ``routes/extractions.py``.
_run_ontology_id = _run_line_item_version_id


def _prov_label(prov: dict | None) -> str:
    """The HUMAN-FACING source label a card prints. Page-level on purpose — "p.1" is what the
    reader wants to see. It is display text and nothing else: never put it in a judgement subject,
    because two printed lines on one page share it. Use ``_prov_anchor`` for identity.

    THE NUMBER IS THE ONE PRINTED ON THE PAGE, when the filing printed one. A PDF page has two
    numbers — its position in the file, and the folio the publisher put on it — and they are not the
    same: on one measured HK filing sheet 186 carries folio 184, on another the two coincide. The
    offset is a property of the document's front matter, not something to compute. A citation exists
    so a person can go and look, and the only number they can look up is the one on the paper, so
    that is the one this returns.

    THE SHEET POSITION IS THE FALLBACK, unlabelled and unchanged, because it is the best available
    answer and it is what this has always said: a spreadsheet has no folio, and neither does a page
    whose footer the classifier could not read (5 of 270 on the filing measured). Keeping the same
    "p.N" shape also keeps every existing reader — and the click-to-source e2e, which finds the chip
    by that shape — working.

    THE PAIR IS SHOWN AND LABELLED IN EXACTLY ONE PLACE, the viewer's own page badge, which sits on
    the image and is inherently about position. That badge printed "p.186 · 184" — both numbers,
    correct, and with nothing to say which was which. It is what a reader reported as "it is showing
    2 page numbers", and labelling it there is what makes a bare "p.184" here unambiguous everywhere
    else.
    """
    if not prov:
        return "—"
    if prov.get("source_kind") == "spreadsheet" and prov.get("sheet"):
        return f"{prov['sheet']}!{prov.get('cell', '')}"
    folio = prov.get("printed_page")
    if folio:
        return f"p.{folio}"
    return f"p.{(prov.get('page_index', 0) or 0) + 1}"


def _prov_place(prov: dict | None) -> tuple:
    """WHERE a value came from, as something to compare — never as something to print.

    A list of sources dedupes so one page is not named twice, and it used to dedupe on the LABEL,
    which was safe only while the label was the sheet number: sheet numbers are unique per page by
    construction. A citation now names the printed folio, and that is not unique by construction —
    a page whose footer could not be read falls back to its sheet position, so sheet 5 with no folio
    and sheet 7 printing folio "6" both render "p.6". Deduping on that string drops one of two
    genuinely different sources and the reader is never told.

    So the comparison is the place and the printing is the label, the same separation ``_prov_label``
    and ``_prov_anchor`` already keep for the judgement subject.
    """
    if not prov:
        return ()
    return (prov.get("source_kind"), prov.get("page_index"), prov.get("sheet"), prov.get("cell"))


def _places_once(contributions: list[dict]) -> list[str]:
    """Each contributing source's label, one per PLACE, in the order first seen."""
    seen: dict[tuple, str] = {}
    for c in contributions:
        label = c.get("src")
        if not label:
            continue
        seen.setdefault(_prov_place(c.get("source")), label)
    return list(seen.values())


# Grid the normalized bbox is snapped to for the identity anchor: thousandths of the page.
#
# THE TWO FAILURE DIRECTIONS ARE NOT SYMMETRIC, so this number is chosen against the worse one.
# Too COARSE and two separately printed lines land on one anchor: they collide on one subject_key,
# and accepting one attributes a named reviewer's verdict to the other — a fabricated judgement,
# which is unacceptable. Too FINE and OCR/re-render jitter moves a line's box across a bucket
# boundary between runs: the anchor changes, the finding reads as new and RE-OPENS, and a reviewer
# is asked to look at something they already looked at — annoying, and safe.
#
# So: err fine. On an A4 page (~842pt tall) a thousandth is ~0.84pt vertically, while the shortest
# line a filing prints is ~7pt — eight buckets tall — so two printed lines cannot share a y
# bucket, and x0/x1 separate two sub-tables printed side by side on the same baseline. Jitter is
# normally a fraction of a point and lands in the same bucket; when it straddles a boundary the
# finding re-opens, which is the direction we chose.
#
# Quantized to an INT rather than kept as a float: the digest must not be hostage to float
# repr ("0.30000000000000004" vs "0.3" hash differently while naming one position).
_ANCHOR_GRID = 1000


def _snap(box, keys: tuple[str, ...]) -> str:
    """``keys`` of one normalized box, snapped to ``_ANCHOR_GRID``, or "" if the box is not one."""
    if not isinstance(box, dict) or not all(isinstance(box.get(k), (int, float))
                                            for k in ("x0", "y0", "x1", "y1")):
        return ""
    return "/".join(str(int(round(float(box[k]) * _ANCHOR_GRID))) for k in keys)


def _prov_anchor(prov: dict | None) -> str:
    """A PRECISE, content-derived source locator, for the judgement subject only.

    ``_prov_label`` returns "p.1" for every line on page 1, and a subject built on it makes two
    printed lines one identity — which is how accepting an unmapped "Others 1,234" came to stamp
    the accepting reviewer's name, time and reason onto a different unmapped "Others 5,678". The
    anchor is derived from the geometry the extractor recorded instead
    (core/models/geometry.py::Provenance), snapped to ``_ANCHOR_GRID``.

    IT ANCHORS ON THE ROW LABEL, NEVER ON THE FIGURE. A subject must be independent of the numbers
    the card prints: evidence changing means "stale, come look again", while a subject changing means
    "different finding", which the screen reports as the old one having been corrected or no longer
    raised. ``Provenance.bbox`` is the VALUE word's box (services/row_reconstruct.py), and a figure's
    box moves when the figure does — "Cash and cash equivalents" printed 1,204 gave
    p0#b798/101/840/118 and the same line printed 12,048 gave p0#b789/…, nine buckets left, because
    right-aligned numbers grow leftwards. So an acceptance on the two check types this whole layer
    was built around ORPHANED on a re-priced figure instead of going stale. ``label_bbox`` is the
    caption's own geometry: it does not move when the amount beside it does, and
    routes/extractions.py::_prov_dict carries it precisely so it can be used here.

    Three fallbacks, in order, each giving up discrimination rather than faking it:

    * a spreadsheet cell is already an exact address that no figure can move, so sheet + cell
      (or the label cell) is used verbatim;
    * a paginated source with no label geometry falls back to the value box's VERTICAL BAND alone —
      the printed line's y extent, which right-alignment does not touch — and deliberately drops x0
      and x1, which do move with the digit count. Two sub-tables printed on one baseline then share
      an anchor, and ``judgement.apply_judgements`` refuses to attribute a judgement to either. A
      refusal is honest; an anchor that silently follows a figure is not;
    * ``#noprov`` when the value carries no provenance at all, and ``#nobox`` for a paginated source
      with no geometry whatsoever (an adapter reporting a page and nothing else). Both are
      page-level, so two such lines on one page collide into that same refusal.
    """
    if not prov:
        return "#noprov"
    if prov.get("sheet"):
        return f"{prov['sheet']}!{prov.get('cell') or prov.get('label_cell') or ''}"
    page = int(prov.get("page_index") or 0)
    label = _snap(prov.get("label_bbox"), ("x0", "y0", "x1", "y1"))
    if label:
        return f"p{page}#l{label}"
    band = _snap(prov.get("bbox") or prov.get("value_bbox"), ("y0", "y1"))
    return f"p{page}#" + (f"y{band}" if band else "nobox")


def _row_ref(r: dict) -> str:
    """A stable handle on ONE extracted row, for an action that has to find it again.

    A run's rows carry no id, and the two handles already in the payload cannot serve: the check id
    embeds the row's INDEX (a render key that moves whenever extraction composition changes) and the
    canonical key is exactly what an unmapped row does not have. So the handle is the identity the
    judgement layer already established for a row — its normalised caption plus ``_prov_anchor``, the
    caption's own geometry — and nothing else. Deliberately NOT the subject key: that one folds in the
    finding's KIND and the concept it was mapped to, so re-mapping a row would change the key of the
    thing being re-mapped, and one row wearing two findings would have two handles.

    Value-independent by construction, which is the property that matters: the analyst reads a figure,
    picks a concept, and the row the server writes to must be the row they were looking at even if a
    concurrent edit changed the amount.
    """
    from app.services import judgement

    first = (r.get("values") or [{}])[0]
    return judgement.subject_key({"k": "row",
                                  "label": judgement.norm(r.get("source_label")),
                                  "anchor": _prov_anchor(first.get("provenance"))})


def _remap_targets(template_def: dict | None, locale: str = "en") -> list[dict]:
    """Every template line a printed row may be re-mapped ONTO, in template order.

    Two kinds of node are left out, and both would be a defect rather than a choice:

    * a CALCULATED line (one declaring a ``rollup``). Mapping a printed row onto a computed subtotal
      writes a figure the rollup then contradicts — the same reason ``_flip_sign_action`` refuses to
      flip one;
    * a section HEADER, which holds no figure at all.

    ``section`` is carried so the client can group the list. 180-odd concepts in one flat select is a
    list nobody can find anything in, and the section is the only grouping an analyst reads the
    statement by.
    """
    from app.services.rollups import calculated_nodes, node_labels

    labels = node_labels(template_def, locale)
    computed = set(calculated_nodes(template_def))
    out: list[dict] = []
    for stmt in (template_def or {}).get("statements", []):
        st = stmt.get("type", "")
        for sec in stmt.get("sections") or []:
            section = labels.get(sec.get("canonical_key") or "") or sec.get("label") or ""
            for node in sec.get("children") or []:
                key = node.get("canonical_key")
                if not key or key in computed or node.get("role") in ("header", "spacer"):
                    continue
                out.append({"canonical_key": key, "label": labels.get(key, key),
                            "statement": st, "section": section})
    return out


def _suggested(r: dict, targets_by_key: dict[str, dict] | None) -> dict | None:
    """The model's suggestion for this row (`services.row_suggestions`), as the card offers it — or
    None: when there is none, when this run's template no longer holds the line it names (a
    template edited since the run), or when the row is on that line already."""
    s = r.get("suggestion") or {}
    key = str(s.get("key") or "")
    if not key or not targets_by_key or key not in targets_by_key:
        return None
    if key == (r.get("canonical_key") or ""):
        return None
    return {"canonical_key": key, "label": targets_by_key[key].get("label") or key,
            "reason": str(s.get("reason") or "")}


def _remap_offer(r: dict, locale: str = "en", explains: list[dict] | None = None,
                 targets_by_key: dict[str, dict] | None = None) -> dict:
    """What a row-shaped finding needs to offer "map this to a different line item".

    The candidate list is NOT in here — it is served once per payload as ``remap_targets``, because
    it is the same 180-odd concepts for every card. What is per card is the handle on the row, the
    caption the analyst is looking at, and where it is filed now.

    A row already re-mapped by hand says so, with who and when: the finding it answered is gone from
    the queue on the next fetch, so without this the only trace of a human decision would be the
    absence of a card.

    ``explains`` lists the calculated lines whose printed difference this row accounts for (see
    ``_explains_for_row``), so the card can say what mapping it would close. Always present, and []
    when the row explains nothing. It preselects nothing: arithmetic cannot choose the line.

    ``suggested`` is the line a model proposed for the row (`_suggested`), with its reason, or None.
    It preselects nothing either: the card shows it beside the control, a person picks it with one
    click, and the remap that applies it is the same one a hand pick goes through.
    """
    prior = r.get("remap") or {}
    note = ""
    if prior:
        was = prior.get("from") or _t("unmapped", locale)
        note = _t("Re-mapped by hand", locale) + f" — {was} → {prior.get('to') or ''}"
        if prior.get("by"):
            note += f" ({prior['by']})"
    return {"row_ref": _row_ref(r),
            "label": r.get("source_label") or "",
            "current_key": r.get("canonical_key") or "",
            "remapped": prior or None,
            "remapped_note": note,
            "explains": explains or [],
            "suggested": _suggested(r, targets_by_key)}


def _gap_explanations(rows: list[dict], template_def: dict | None, basis: str, *,
                      cross_check: "_CrossCheck", line_item_set=None,
                      pages: list[dict] | None = None, targets=None,
                      netted_cur: dict | None = None, netted_prior: dict | None = None,
                      calc_cur: dict | None = None, calc_prior: dict | None = None,
                      locale: str = "en", stats: dict | None = None) -> dict:
    """The printed rows that explain this basis's calculated differences — see
    ``services.gap_explanation``. {} without a template.

    The candidates are exactly the rows that raise an unmapped card (``_unmapped_card_positions``),
    so a named row always has a card to be mapped from, and the destinations are exactly what the
    card's select offers (``_remap_targets``). Read time only: nothing is stored.
    """
    if template_def is None:
        return {}
    from app.services.gap_explanation import explain_gaps, section_tokens

    return explain_gaps(
        rows, template_def, basis,
        candidates=_unmapped_card_positions(rows, template_def),
        remap_targets=[t["canonical_key"] for t in _remap_targets(template_def, locale)],
        tolerance=cross_check.tolerance, section_of_key=section_tokens(line_item_set),
        pages=pages or [], targets=targets, netted_cur=netted_cur, netted_prior=netted_prior,
        calc_cur=calc_cur, calc_prior=calc_prior, stats=stats)


def _whole(v: float) -> str:
    """A figure as every card prints it — whole units, the way ``judgement.q`` quantizes them, so a
    remainder of -0.2 reads "0" rather than "-0"."""
    from app.services import judgement

    return f"{judgement.q(v):,.0f}"


def _explained_sections(ex, targets_by_key: dict[str, dict]) -> list[str]:
    """The template section labels, in order and once each, of the lines in the explaining row's
    printed section that the total is built from — [] when the destinations were not drawn from
    the row's section (it is unknown, or the run has no section vocabulary), because the pool is
    then every line of the total and naming its sections would say nothing."""
    out: list[str] = []
    if ex.section:
        for k in ex.pool:
            label = (targets_by_key.get(k) or {}).get("section") or ""
            if label and label not in out:
                out.append(label)
    return out


def _explanation_payload(ex, rows: list[dict], template_def: dict | None, locale: str,
                         targets_by_key: dict[str, dict]) -> dict:
    """One explanation as the statement row and the review card serve it.

    ``v1``/``v2`` are the row's figures AS PRINTED; ``remainder1``/``remainder2`` are what the total
    would still differ by once it is mapped, as computed minus printed (a card's delta convention).
    """
    from app.services.rollups import node_labels

    row = rows[ex.row_index]
    return {
        "row_ref": _row_ref(row),
        "label": row.get("source_label") or "",
        "src": _prov_label(ex.source), "src2": _prov_label(ex.source2),
        "source": ex.source, "source2": ex.source2,
        "v1": ex.v1, "v2": ex.v2,
        "v1_display": _whole(ex.v1), "v2_display": _whole(ex.v2),
        "remainder1": ex.remainder1, "remainder2": ex.remainder2,
        "remainder1_display": _whole(ex.remainder1), "remainder2_display": _whole(ex.remainder2),
        "closes": ex.closes,
        "sections": _explained_sections(ex, targets_by_key),
        "statement": ex.statement,
        "basis": ex.basis,
        "target": ex.target,
        "target_label": node_labels(template_def, locale).get(ex.target, ex.target),
        "note": _t(_EXPLAINED_CLOSES if ex.closes else _EXPLAINED_PARTIAL, locale),
    }


def _attach_explanations(checks: list[dict], explanations_by_basis: dict[str, dict],
                         rows: list[dict], template_def: dict | None, locale: str,
                         targets_by_key: dict[str, dict]) -> None:
    """Put the explanation on the card that REPORTS the difference it explains.

    Matched on ``_assertion_of`` — the same (target, basis, period, |difference|) equality the
    suppression uses — so it lands on whichever card is actually served for the line: the
    calculated card, or the structural card that suppressed it (Total current liabilities on the HK
    and Ind AS sets is a section reconciliation). A guard asserts no difference and gets none.
    ``explained_by`` is outside ``subject`` and ``evidence``, so no card's identity moves.
    """
    from app.services import judgement

    for card in checks:
        if card.get("type") not in ("calculated_mismatch", "structural"):
            continue
        a = _assertion_of(card)
        if a is None or a[2] not in ("current", "prior"):
            continue
        ex = (explanations_by_basis.get(a[1]) or {}).get(a[0])
        if ex is None:
            continue
        if abs(judgement.q(ex.gap1 if a[2] == "current" else ex.gap2)) == a[3]:
            card["explained_by"] = _explanation_payload(ex, rows, template_def, locale,
                                                        targets_by_key)


def _explains_for_row(i: int, explanations_by_basis: dict[str, dict],
                      template_def: dict | None, locale: str,
                      targets_by_key: dict[str, dict]) -> list[dict]:
    """The calculated lines row ``i`` explains, for its unmapped card: consolidated before
    standalone, then template order."""
    from app.services.rollups import node_labels

    mine = [ex for basis in ("consolidated", "standalone")
            for ex in (explanations_by_basis.get(basis) or {}).values() if ex.row_index == i]
    if not mine:
        return []
    labels = node_labels(template_def, locale)
    return [{"target": ex.target, "target_label": labels.get(ex.target, ex.target),
             "basis": ex.basis, "statement": ex.statement, "closes": ex.closes,
             "sections": _explained_sections(ex, targets_by_key)} for ex in mine]


def _low_conf_threshold() -> float:
    """Mapping confidence below which a line routes to review — the same threshold the mapper
    uses to auto-accept, so the two never disagree."""
    from app.config import get_settings

    return get_settings().extraction.auto_accept_confidence


# DELETED with the low-confidence card: `_CONF_BAND` and `_confidence_evidence`.
#
# They quantized a mapping's score into 10-point bands so an acceptance survived jitter but not a
# collapse, and kept the METHOD exact because 'fuzzy' and 'llm' are different kinds of evidence for
# the same claim. Both were right, and both were about a card that no longer exists: a mapping's
# strength is not one of the three things this queue reports, so no acceptance is fingerprinted on
# it. The band-quantizing idea survives in `_prov_anchor` (geometry) and `judgement.q` (figures),
# which are the two places a re-run still wobbles. See the git history of this file for the reasoning
# and tests/test_review_judgement.py for the five tests that went with them.


def _row_value(rows: list[dict], key: str, basis: str = "consolidated", period: str = "current"):
    """One concept's figure — exactly the figure the statement grid shows for it.

    Read through ``concept_value`` so the accounting checks validate the number on screen: the
    sum when several printed lines map to the concept, or the analyst's manual value when one
    was entered. Checking a different number than the grid displays is worse than not checking.
    """
    return _concept_value([r for r in rows if r.get("canonical_key") == key], basis, period)


_BALANCE_KEYS = {
    "assets": "bs_total_assets",
    "assets_derived": ("bs_non_current_assets__total_non_current_assets",
                       "bs_current_assets__total_current_assets"),
    "eqliab": "bs_total_equity_and_liabilities",
    "eqliab_derived": ("bs_equity__total_equity",
                       "bs_non_current_liabilities__total_non_current_liabilities",
                       "bs_current_liabilities__total_current_liabilities"),
}


def _balance_sides(rows: list[dict], basis: str, period: str) -> tuple[float | None, float | None,
                                                                      bool]:
    """The two sides of the accounting identity, derived from subtotals when the filing does
    not print the totals themselves.

    Plenty of statements — HK/PRC ones especially — never print a "Total assets" line: they run
    non-current assets, current assets, then "Total assets less current liabilities". Requiring
    the printed total meant the identity check silently never ran on exactly those filings.
    Both sides are reconstructed from the section subtotals instead, which the template already
    defines, so the identity is genuinely checked. Returns (assets, equity+liabilities,
    whether either side was derived, the concepts the two figures were actually read from).

    That last element is what lets the queue say which extracted lines this finding NAMES without
    a second function guessing at the same key list from the outside.
    """
    def v(key: str):
        return _row_value(rows, key, basis, period)

    used: list[str] = []
    assets, derived = v(_BALANCE_KEYS["assets"]), False
    if assets is not None:
        used.append(_BALANCE_KEYS["assets"])
    else:
        nca, ca = (v(k) for k in _BALANCE_KEYS["assets_derived"])
        if nca is not None and ca is not None:
            assets, derived = nca + ca, True
            used += list(_BALANCE_KEYS["assets_derived"])

    eqliab = v(_BALANCE_KEYS["eqliab"])
    if eqliab is not None:
        used.append(_BALANCE_KEYS["eqliab"])
    else:
        eq, ncl, cl = (v(k) for k in _BALANCE_KEYS["eqliab_derived"])
        if eq is not None and ncl is not None and cl is not None:
            eqliab, derived = eq + ncl + cl, True
            used += list(_BALANCE_KEYS["eqliab_derived"])
    return assets, eqliab, derived, used


def _flip_sign_action(res: dict, rows: list[dict], template_def: dict | None,
                      locale: str) -> dict | None:
    """The one MECHANICAL fix this product offers: reverse the sign of the single figure the
    structural check already named as the culprit.

    Every condition below refuses the button rather than offering one that would do the wrong
    thing, because a button that lands on the wrong line is worse than prose telling the analyst
    to look:

    * the suspect is whichever concept ``_sign_suspect`` (structural_checks.py:510) named, and no
      other. That function already declines to name a candidate when two tie, on the grounds that
      a wrong pointer is worse than none; the judgement is reused here, never re-derived;
    * exactly ONE printed row may map to the concept. PATCH replaces a multi-row concept's SUM
      with the typed figure, so flipping a composed concept would destroy the composition — and
      which of the printed lines carries the wrong sign is precisely what a human must decide;
    * the slot must not already carry a typed figure. A machine flip must never overwrite an
      analyst's value, which also means the button cannot be clicked twice; a revert brings
      it back;
    * the suspect must not be a template-CALCULATED subtotal. Flipping one writes an override the
      rollup then honours, papering over the mis-signed component that is the actual defect.

    Without ``template_def`` that last exclusion cannot be tested at all, and a fix that cannot
    be checked is not offered.
    """
    from app.services.rollups import node_labels

    d = res.get("details") or {}
    suspect = d.get("sign_suspect")
    basis, period = d.get("basis"), d.get("period_label")
    if not template_def or not isinstance(suspect, str) or not suspect:
        return None
    if basis not in ("consolidated", "standalone") or not isinstance(period, str) or not period:
        return None
    group = [r for r in rows if r.get("canonical_key") == suspect]
    if len(group) != 1 or _edited_for(group[0], basis, period):
        return None
    current = _concept_value(group, basis, period)
    if not isinstance(current, (int, float)) or current == 0:
        return None
    if suspect in _calculated(rows, template_def, basis, period, locale):
        return None
    flipped = -float(current)
    # The edit is recorded with the RULE that prompted it and the concept it names, so
    # `edit_comments` says why the figure was changed rather than that it was.
    reason = _t("Sign flipped on the figure the structural check named as the one whose sign, "
                "reversed, would satisfy the relation", locale)
    rule_id = res.get("rule_id") or ""
    return {
        "kind": "flip_sign", "canonical_key": suspect, "basis": basis, "period": period,
        "label": node_labels(template_def, locale).get(suspect, suspect),
        "from": float(current), "to": flipped,
        # Formatted here, not in the browser: the card prints ':,.0f' everywhere and the client
        # formats no figure — which is also why judgement.q quantizes evidence to whole units.
        "from_display": f"{float(current):,.0f}", "to_display": f"{flipped:,.0f}",
        "comment": f"{reason} ({rule_id}: {suspect})." if rule_id else f"{reason} ({suspect}).",
    }


def _structural_inputs_edited(d: dict, rows: list[dict], locale: str,
                              live: bool = False) -> dict:
    """Whether a figure this relation uses has been typed over or re-mapped.

    ``live`` says the relation was evaluated from the rows as they now stand
    (``_structural_for_run``): the card then already carries the edit — a flip that fixed it took
    the card away — and the note says the relation is evaluated with the edited figure.

    Otherwise the relation is the one ``run.result["structural"]`` stored at extraction, which
    nothing recomputes, so the card survives its own correction until the next extraction. Rather
    than let it look like a button that did nothing, it says so: after a successful flip
    ``fix_action`` becomes null (the slot is now edited) and this note explains why the finding is
    still on screen.
    """
    # A guard's `target`/`components` are the FIRST violation and the rest, so on a guard the set
    # that matters is `violations_keys` — every line the card lists. Naming only the first would
    # under-report an edit exactly the way the guard's evidence used to under-report a violation.
    keys = {d.get("target") or "", *(d.get("components") or []),
            *(d.get("violations_keys") or [])}
    basis, period = d.get("basis") or "consolidated", d.get("period_label")
    edited = sorted({r.get("canonical_key") for r in rows
                     if r.get("canonical_key") in keys and r.get("canonical_key")
                     and _edited_for(r, basis, period)})
    # A ROW RE-MAPPED ONTO OR OFF ONE OF THESE LINES changes the relation's inputs just as an edit
    # does, and the relation is not recomputed either: after "Map it" the calculated and unmapped
    # cards go at read time while this one stays until the next extraction. The flag the remap
    # writes names both ends ("remapped_by_reviewer:<from>-><to>"). A row with no figure on this
    # relation's basis moved nothing in it.
    remapped: set[str] = set()
    for r in rows:
        if not _basis_values(r, basis):
            continue
        for flag in r.get("flags") or []:
            if str(flag).startswith("remapped_by_reviewer:"):
                ends = str(flag).split(":", 1)[1].split("->")
                remapped |= {k for k in ends if k and k in keys}
    notes = []
    if edited:
        notes.append(_t(_EDITED_INPUT_LIVE if live else
                        "A figure this relation uses has been edited since it was evaluated. The "
                        "relation is re-evaluated on the next extraction.", locale))
    if remapped:
        notes.append(_t(_REMAPPED_INPUT_LIVE if live else _REMAPPED_INPUT_NOTE, locale))
    return {"inputs_edited": bool(edited or remapped),
            "inputs_edited_keys": sorted(set(edited) | remapped),
            "inputs_edited_note": " ".join(notes)}


def _guard_violation_label(v: dict) -> str:
    """The lines one guard violation names, as the card's row label.

    A violation dict is shaped by its predicate (``_guard_slot``): a signed key, an aggregate plus
    the components loaded beside it, or a pair asserted equal. All of them are canonical keys, so
    the label is locale-free by construction — the same reason a component list is keyed on
    canonical_key rather than its localized label.
    """
    names = [str(x) for x in (v.get("key"), v.get("aggregate"), v.get("non_zero")) if x]
    names += [str(x) for x in (v.get("equal") or [])]
    names += [str(x) for x in (v.get("components") or [])]
    label = " · ".join(dict.fromkeys(names))
    return f"{label} ({v['expected']})" if v.get("expected") else label


# The figure fields a violation can carry, in the order they are printed. Named explicitly rather
# than "every numeric-looking value", so a new field in `_guard_slot` shows up as a missing figure
# on the card (fix it here) instead of silently joining a fingerprint nobody displayed.
_GUARD_FIGURE_FIELDS = ("value", "aggregate_value", "non_zero_value")


def _guard_violations(d: dict) -> dict[str, str]:
    """A guard's violation set as ``{lines: figures}`` — what the card prints and what the
    evidence digest is taken over, so the two cannot disagree."""
    from app.services import judgement

    out: dict[str, str] = {}
    for v in d.get("violations") or []:
        figures = [f"{judgement.q(v[f]):,.0f}" for f in _GUARD_FIGURE_FIELDS
                   if v.get(f) is not None]
        # …then each loaded component's own figure, in the order the label names them (a
        # mutually_exclusive violation): every figure the guard read is one the digest moves on.
        figures += [f"{judgement.q(x):,.0f}" for x in (v.get("component_values") or {}).values()
                    if x is not None]
        out[_guard_violation_label(v)] = " / ".join(figures) if figures else "—"
    return out


def _guard_check(res: dict, d: dict, locale: str, live: bool = False) -> dict:
    """A failed rulebook GUARD as a review item, fingerprinted on its VIOLATION SET.

    A guard leaves ``RuleResult.expected``/``actual``/``difference`` at their None defaults
    (core/models/reports.py:38-40) and puts everything it asserts in ``details.violations`` /
    ``violations_keys``. Built like an arithmetic relation, its card therefore printed "Reported 0
    · Sum of template components 0 · Difference 0" — three numbers derived from nothing — and
    fingerprinted exactly those constants. An acceptance on a guard could then NEVER go stale: a
    mapping regression that took the same BLOCKING guard from one violated key to nine left the
    subject unchanged and the evidence byte-identical, so nine violations came back as 'accepted'
    by a person who examined one, dropped out of ``summary.open``, out of the red counter and out
    of the commentary's data-quality count. The stale mechanism was structurally unreachable for
    every guard kind — sign_expectation, consolidation_eliminated, mutually_exclusive,
    equal_values, equal_while_third_non_zero.

    So the card shows the violation set and the digest is taken over the same set: it moves when a
    violation is added, removed, or its figure changes. ``delta`` is "—" rather than a computed
    zero, because a guard has no difference to report.

    THE SUBJECT IS THE GUARD, AND NOTHING THE VIOLATIONS OR THE RULEBOOK'S ORDER DECIDE. It used to
    be ``{rule_id, scope, target}``, and both halves of that were wrong:

    * ``rule_id`` is ``guard:{predicate}:{keys[0]}`` (structural_checks.py), so two rulebook
      sentences sharing a predicate and a first key were ONE identity — verified against the real
      loader with two ``equal to`` sentences both starting bs_equity__non_controlling_interests.
      Run 1 fails sentence A and a reviewer accepts; run 2 sentence A passes and sentence B fails,
      and B was served 'stale' carrying A's reviewer, A's reason and A's figures on a BLOCKING
      finding nobody had examined. ``structural_checks._unique`` then made the id unique by
      appending the sentence's 1-based ORDINAL among those sharing the base id — and an ordinal is a
      fact about POSITION, about neither the guard nor its figures. Deleting an unrelated sentence A
      renumbered a byte-identical, still-failing sentence B from ``…#2`` to ``…#1``, which moved
      subject_key and orphaned the acceptance under "corrected, or no longer raised". So the id is
      not in the identity at all: the sentence itself and the operands it names are, and those
      cannot be moved by another sentence being edited, added or removed. The id stays on the card
      (``id``/``where``) for the SCREEN's DOM key and coverage's per-rule alarms, which have only
      the id — a stored judgement is not pinned to it;
    * ``target`` is ``violations[0]["key"]`` for sign_expectation — DERIVED FROM THE FIGURES. One
      more violated key changed the SUBJECT, so the acceptance detached and the screen reported the
      finding as corrected or no longer raised while the blocking guard was failing on MORE lines
      than when it was accepted. A subject must move only when the claim changes; a figure moving
      belongs in the evidence, where it reads as 'stale' — come look again.

    ``rule`` is whitespace/case-collapsed (``judgement.norm``): re-wrapping a rulebook sentence is
    not a different assertion, while re-writing it is — and that legitimately withdraws an
    acceptance made against what the sentence used to say.
    """
    from app.services import judgement

    def L(s: str) -> str:
        return _t(s, locale)

    violations = _guard_violations(d)
    keys = ", ".join(sorted(d.get("violations_keys") or []))
    asserts = [str(k) for k in (d.get("guard_keys") or [])]
    calc = [[L("Rule"), str(d.get("rule_text") or d.get("guard") or ""), False],
            [L("Lines in violation"), keys or "—", True],
            [L("Violations"), str(len(violations)), False]]
    # The operands the SENTENCE names, printed because they are part of the identity a reviewer's
    # acceptance is pinned to — and because they are what distinguishes this guard from another one
    # the rulebook may state under the same predicate. sign_expectation names none: it scans every
    # concept with a declared sign convention, and the row would be an empty assertion.
    if asserts:
        calc.append([L("Concepts the rule names"), " · ".join(asserts), False])
    calc += [[label, figures, False] for label, figures in violations.items()]
    return {
        "id": f"chk-guard-{res.get('rule_id')}-{res.get('scope_key')}",
        "type": "structural", "icon": "≠",
        "title": L("Rulebook guard failed"),
        "where": f"{res.get('rule_id')} · {res.get('scope_key')}",
        "severity": L("Check failed"), "tone": "high",
        # No difference exists for a guard: it asserts a condition, not an equality.
        "delta": "—", "target": d.get("target") or "",
        # Every line in the violation set — the card lists them all, so a finding stands against
        # each. `target` is only the first of them.
        "names": sorted(str(k) for k in (d.get("violations_keys") or []) if k),
        "calc": calc,
        # `live`: evaluated from the figures as they now stand, so a correction re-evaluates it.
        "fix": L(_GUARD_FIX_LIVE if live else
                 "The rulebook declares this must hold, and it does not for the lines listed. "
                 "Check each one against the document; the guard is re-evaluated on the next "
                 "extraction."),
        # A guard is not an arithmetic relation, so it does not share the relation's subject kind:
        # the two carry different fields, and one `k` over two shapes is how `target` came to mean
        # "the declared total" on one card and "whichever key happened to break first" on the other.
        "subject": {"k": "guard",
                    "scope": str(res.get("scope_key") or ""),
                    "predicate": str(d.get("guard") or d.get("op") or ""),
                    "asserts": asserts,
                    "rule": judgement.norm(d.get("rule_text") or "")},
        "evidence": {
            # The violation set, and its size beside it so a set that grew still moves the digest
            # even if two violations were to render under one label.
            "violations": violations,
            "violation_count": len(violations),
            "violations_keys": keys,
        },
        # A guard names no single suspect figure (`sign_suspect` is None by construction), so there
        # is no mechanical fix to offer — and a button that cannot land on one line is not offered.
        "fix_action": None,
    }


# ONE assertion a served card makes: this target, in this scope, is out by this much. Every finding
# that reports a difference is suppressed on ASSERTIONS and never on bare targets, because "a card
# mentions this target" and "a card already tells the reader about this difference" are different facts,
# and only the second one makes a second card a duplicate. There used to be a weaker question beside
# it — "does this template line already have a card here at all" — for the one finding that reported no
# difference to compare (`uncomputed`); that finding is no longer raised, and the weaker test went with
# it, so an assertion is now the ONLY grounds on which a card is dropped.
#
# `covered` used to be a set of bare target strings, and that cost two blocking findings on the
# shipped rulebook. An equity-closing card whose target is bs_equity__total_equity — asserting a
# 1,000 break between the equity statement's closing row and the balance sheet — suppressed
# rollup:bs_equity__total_equity and section_reconciliation:bs_s5_equity, which assert a 2,500 break
# between total equity and its own components. Same target, a different statement about it, and the
# 2,500 was then reported NOWHERE while `failed_reported_elsewhere` counted it as raised above. The
# key also carried no scope, so the consolidated balance card — hardcoded to consolidated/current —
# deleted a 900 break in the STANDALONE column it makes no claim about at all.
_Assertion = tuple[str, str, str, int]

# Where each card kind keeps the difference it prints — EVERY kind that prints one, because this map
# is what a card declares about itself, read both to build the set of what is already on screen and to
# ask whether a new card would restate it.
#
# A kind absent from this map declares NO assertion and therefore suppresses nothing, which is the
# safe default: it over-reports, and it cannot lose a finding. The row-shaped kind (`unmapped`) is
# absent because it names a CAPTION rather than a template line and prints no difference; a guard is
# absent for a stronger reason still — see `_assertion_of`. A card type added later without a key here
# is over-reported until someone adds one, which is the failure direction to prefer.
# EVERY CARD KIND THIS QUEUE MAY SERVE, in its two shapes — the product rule, written down.
#
# The queue carries exactly three things: an extracted figure from the FACE of a statement that
# reaches no line of the output; a validation rule that failed; and a section subtotal that does not
# match the values under it. The first is row-shaped (one printed line, one caption, a re-map offer);
# the second and third are accounting findings (a relation between concepts, no single edit to offer).
#
# Declared here rather than left implicit in the builders' literals, because THREE readers have to
# agree about it and two of them are not in this module: the chip set below, whose `types` partition
# the served list, and the seeded sample (api/routes/projects.py::_DEMO_TAB_LABELS), which is the
# first thing a new user sees. The sample used to speak its own vocabulary — `subtotal`, `sign`,
# `note` — and so advertised a "Note reconciliation" category the real route does not raise while
# showing no card at all for the category that matters most. `_assert_known_kinds` holds every card
# to this, so a kind added without a chip fails loudly here instead of going invisible on screen.
#
# Retired, and not to be re-added without the product decision that put them here: `low_confidence`
# (a mapping's strength is a property of the mapping, not a finding — counted as `weak_mappings`),
# `off_template` (folded into `unmapped`: one category, two ways in), `uncomputed` (a subtotal with no
# components is a coverage fact, reported in the coverage band and the line's own note) and
# `note_tie`.
#
# Two kinds sit beside the three, each with a chip of its own (see `_swept_checks` and
# `_conflict_checks`): `swept`, a printed row the residual stage placed in an Others line, and the
# conflict pair `readings_disagree` / `model_replaced_printed`. They are declared in
# `_SWEPT_TYPES` and `_CONFLICT_TYPES`, which `_assert_known_kinds` holds the queue to as well.
_ACCOUNTING_TYPES = frozenset({"balance", "equity_tie", "structural", "calculated_mismatch",
                               "containment_gap"})
_ROW_SHAPED_TYPES = frozenset({"unmapped"})


def _assert_known_kinds(checks: list[dict]) -> None:
    """Every served card is a kind the queue declares. Raises rather than serving an unlisted one.

    A new kind reaches the screen through the chips, and the chips are built from the declaration
    above — so an unlisted kind is a card no chip counts: invisible under every filter, and counted
    in the "All" total that then disagrees with the sum of the others. That is the
    counts-disagree-with-content defect this file has been bitten by repeatedly, and it is cheaper to
    fail here than to find it on a screen.
    """
    unknown = sorted({str(c.get("type")) for c in checks} - _ACCOUNTING_TYPES - _ROW_SHAPED_TYPES
                     - _SWEPT_TYPES - _CONFLICT_TYPES)
    if unknown:
        raise AssertionError(
            f"review card kinds not declared in _ACCOUNTING_TYPES/_ROW_SHAPED_TYPES/_SWEPT_TYPES/"
            f"_CONFLICT_TYPES: {unknown}. "
            "Add the kind to the right set AND give it a chip, or the card is invisible on screen.")


_ASSERTED_DIFF_KEY = {
    "balance": "diff",
    "equity_tie": "diff",
    "structural": "diff",
    "calculated_mismatch": "diff",
    # A containment gap declares one too — this target, in this column, is out by this much — and it
    # is registered because the calculated path is tested against the cards above it. Registering it
    # is what makes that true; absent from here it would assert nothing and the comment at its call
    # site would be describing something that does not happen.
    "containment_gap": "diff",
}


_CHILDREN_FLAG = "contains_mapped_children:"
_GAP_FLAG = "containment_unexplained:"


def _demoted_parent(row: dict) -> list[str] | None:
    """The concepts a DEMOTED GROSS PARENT was replaced by, or None if this row is not one.

    A filing that prints "Cash and cash equivalents" and, under it, the restricted and pledged
    balances that are part of it, has printed the parent GROSS. Filing both double-counts, so
    ``map_line_items._enforce_containment`` un-files the parent — clears its ``canonical_key`` and
    demotes it to a subtotal — and records what replaced it in this flag.

    THE FLAG IS THE POSITIVE SIGNAL, and a cleared key is not: a row with no key is the shape of a
    mapping failure AND the shape of a deliberate demotion, and only the flag tells them apart.
    Read here so that both readers below ask one question — the queue, which must not report a
    demotion as "nothing recognised this caption", and the containment card, which reports what
    actually went wrong when something did.
    """
    flags = row.get("flags") or []
    if row.get("canonical_key"):
        return None
    kids = next((f for f in flags if f.startswith(_CHILDREN_FLAG)), None)
    if kids is None:
        return None
    return [k for k in kids[len(_CHILDREN_FLAG):].split(",") if k]


def _containment_checks(rows: list[dict], locale: str, template_def: dict | None) -> list[dict]:
    """A printed aggregate the components extracted under it do not account for.

    THE THIRD CATEGORY, on the one shape of it that is not a template rollup. A gross parent whose
    children are also on the face is un-filed to stop the section counting the money twice
    (``map_line_items._enforce_containment``) — and where the children do not add up to the parent,
    part of the printed figure now appears on NO line at all. The stage's own comment says why that
    has to be reported: "without that, unfiling silently removes the unexplained part of the figure
    from the statement and every remaining check ties."

    IT USED TO BE REPORTED BY ACCIDENT, and that is what this replaces. The stage appended
    ``low_mapping_confidence`` to route the row to review, so the finding arrived as a
    low-confidence card — a card about a mapping's strength, describing a row whose mapping was an
    EXACT match at 1.0. When that card went, this row still reached the queue, now as ``unmapped``,
    printing "— (no confident match)" about a caption the mapper had recognised perfectly. Both
    labels were wrong about the same real defect. This says what happened.

    A demotion whose children DO account for the parent raises nothing: the money is all on the
    face, through the children, which is the outcome the containment pass exists to produce.

    THE ARITHMETIC IS RECOMPUTED FROM THE SERVED ROWS, not read off the stage's flag (which carries
    only a column count). The card then prints the same figures the grid does — the rule this module
    keeps everywhere: checking a different number than the reader is shown is worse than not
    checking.
    """
    def L(s: str) -> str:
        return _t(s, locale)

    from app.services import judgement
    from app.services.rollups import node_labels

    names = node_labels(template_def, locale) if template_def else {}
    groups: dict[str, list[dict]] = {}
    for r in rows:
        k = r.get("canonical_key")
        if k:
            groups.setdefault(k, []).append(r)

    out: list[dict] = []
    for i, r in enumerate(rows):
        kids = _demoted_parent(r)
        if not kids:
            continue
        # THE ARITHMETIC BELOW DECIDES, NOT THE STAGE'S FLAG. The stage writes
        # `containment_unexplained` when the components did not account for the parent AT EXTRACTION
        # TIME, and this queue is rebuilt from the current figures on every fetch: an analyst edit to
        # a child can close a gap the stage found, or open one it did not. Gating on the flag would
        # keep serving the first and never serve the second — a real break, on no card, after an edit
        # the analyst made in this very screen. So the flag is read for the NAME only.
        gap = next((f for f in (r.get("flags") or []) if f.startswith(_GAP_FLAG)), None)
        # The concept this row WAS before it was un-filed. Only the flag remembers — the key was
        # cleared — so with no flag the card is identified by the caption instead, exactly as the
        # row-shaped card identifies a row with no concept. `target` is a caption there too.
        aggregate = (gap[len(_GAP_FLAG):].rsplit(":", 1)[0] if gap
                     else (r.get("source_label") or ""))
        if not aggregate:
            continue                # nothing to name it by at all: no card rather than a blank one
        label = r.get("source_label") or names.get(aggregate, aggregate)
        # BOTH COLUMNS, like the relation checks beside it (9 current + 9 prior on the filing this
        # was measured against) and unlike the calculated path, which is current-only. A break in the
        # prior column is a real break — the figures are extracted, served and exported — and this
        # card's arithmetic is available per column, so there is nothing to scope away. Do not narrow
        # it to current for symmetry with `_calculated_checks`; that path's limit is its own.
        for basis in ("consolidated", "standalone"):
            for period in ("current", "prior"):
                # A group of ONE, deliberately: the same reader the components go through and the
                # same one the grid uses, so the figures on the card are the figures on screen.
                printed = _concept_value([r], basis, period)
                if printed is None:
                    continue
                parts = [(k, _concept_value(groups.get(k, []), basis, period)) for k in kids]
                got = [(k, v) for k, v in parts if v is not None]
                if not got:
                    continue        # nothing to compare in this column, not a disagreement
                total = sum(v for _k, v in got)
                diff = printed - total
                if abs(diff) <= _CALC_TOLERANCE:
                    continue
                out.append({
                    "id": f"chk-containment-{i}-{basis}-{period}",
                    "type": "containment_gap", "icon": "⊃",
                    "title": L("Printed total does not match the lines that replaced it"),
                    "where": f"{label} · {basis}/{period}",
                    "severity": L("Check failed"), "tone": "high",
                    "delta": f"{diff:,.0f}", "target": aggregate,
                    # The parent is NOT named: it carries no key, so no grid line is it. The children
                    # are, because they are the lines an analyst checks against the page.
                    "names": [k for k, _v in got],
                    "calc": [[L("Printed in the document"), f"{printed:,.0f}", False],
                             [L("Sum of the lines that replaced it"), f"{total:,.0f}", True],
                             [L("Not on any line"), f"{diff:,.0f}", False],
                             *[[names.get(k, k), f"{v:,.0f}", False] for k, v in got]],
                    "fix": L("This caption was printed as a combined total and its components are "
                             "on the face as well, so the combined line was removed to stop the "
                             "section counting the money twice. The components do not add up to "
                             "it, so the difference is on no line: a component is missing from the "
                             "extraction, or this caption is not their total. Check the page."),
                    "subject": {"k": "containment_gap", "key": aggregate, "basis": basis,
                                "period": period},
                    "evidence": {"printed": judgement.q(printed),
                                 "components_total": judgement.q(total),
                                 "diff": judgement.q(diff),
                                 "components": {k: judgement.q(v) for k, v in got}},
                })
    return out


def _card_scope(check: dict) -> tuple[str, str] | None:
    """The COLUMN a served card makes its claim about, as (basis, period) — or None when it names
    none.

    TWO VOCABULARIES, ONE QUESTION, ONE READER. The accounting cards declare the pair outright as
    ``subject.basis``/``subject.period``; a relation card carries the evaluator's ``scope_key``, which
    is that same pair spelled as one string (services/structural_checks.py::_scope). Both suppression
    questions ask this, so it is answered here once: the suppression key that carried NO scope is how
    a consolidated card came to delete a standalone-column break, and a second reader inventing a
    third spelling of the pair is how that would come back.

    None for the row-shaped findings (unmapped, off-template, low-confidence). Those are about one
    printed line rather than a column, and their ``target`` is that line's CAPTION rather than a
    template key — so they own no template line in any column and may silence nothing. Stated rather
    than left to the fact that a caption does not usually collide with a canonical key.
    """
    subject = check.get("subject") or {}
    basis, period = subject.get("basis"), subject.get("period")
    if basis and period:
        return str(basis), str(period)
    # `scope_key` is "{basis}/{period}", with "—" for a period the slot could not name. Partitioned
    # rather than split so a malformed value yields None and keeps the card it would have silenced.
    basis, _, period = str(subject.get("scope") or "").partition("/")
    return (basis, period) if basis and period else None


def _assertion_of(check: dict) -> _Assertion | None:
    """What this card tells the reader, or None when it does not say all of it.

    None is not a failure — it means this card may not stand in for anything else. Every part has
    to be present and comparable: a card that cannot name its scope cannot be shown to be about the
    same column as the relation it would silence.
    """
    subject = check.get("subject") or {}
    # A guard asserts a CONDITION rather than an equality, so it is not the duplicate of any
    # arithmetic relation — and its own `target` is derived from the violations for several
    # predicates, which must never decide whether another card exists.
    if subject.get("k") == "guard":
        return None
    diff_key = _ASSERTED_DIFF_KEY.get(str(subject.get("k") or ""))
    target, scope = check.get("target"), _card_scope(check)
    if not (diff_key and target and scope):
        return None
    diff = (check.get("evidence") or {}).get(diff_key)
    if diff is None:
        return None
    # Magnitude, not sign: a rollup computes target − sum where the balance identity computes
    # assets − (equity + liabilities), so one break legitimately reaches the two cards with
    # opposite signs. Matching on magnitude suppresses that true duplicate; it cannot merge two
    # DIFFERENT differences, which is the failure this function exists to prevent.
    return (str(target), *scope, abs(int(diff)))


def _reported_assertions(checks: list[dict]) -> set[_Assertion]:
    """Everything the cards above already tell the reader — the only grounds for dropping a card.

    ``checks`` is the cards ALREADY SERVED, and never a list containing the card being tested against
    it: every card asserts what it asserts, so a list including it answers "yes, that is reported" for
    the card itself and drops it. Both callers pass the queue as it stands before the batch they are
    about to build.
    """
    return {a for a in (_assertion_of(c) for c in checks) if a is not None}


def _relation_reported_elsewhere(res: dict, reported: set[_Assertion]) -> bool:
    """True when this failed ARITHMETIC relation's difference is already raised by a card above it.

    ONE spelling of the suppression, read by the emitter (``_structural_checks``) and by the count
    the coverage band prints beside its failed bucket (``failed_reported_elsewhere``). The two used
    to be two expressions of one decision, and they disagreed about guards: the emitter dropped a
    guard whose figure-derived ``details.target`` collided with a target the balance card owned,
    while the count reported that guard as "reported elsewhere" when NOTHING reported it.

    A GUARD IS NEVER SUPPRESSED — it asserts a condition rather than an equality, so it is not a
    duplicate of any arithmetic card.

    Suppression requires the SAME difference about the SAME target in the SAME column, and anything
    short of that shows the card. That default is the point: a duplicate card is noise a reader can
    see past, while a dropped one is a blocking finding reported nowhere — and if this relation's
    scope is spelled in a vocabulary the cards do not use, "no match" is the answer that keeps it on
    screen. ``period_label`` is the slot name (services/periods.py CURRENT/PRIOR), the same
    vocabulary the card subjects carry, so the comparison is between like and like today.
    """
    d = res.get("details") or {}
    if res.get("status") != "fail":
        return False
    if res.get("kind") == "guard" or d.get("guard"):
        return False
    target, basis, period = d.get("target"), d.get("basis"), d.get("period_label")
    difference = res.get("difference")
    if not (target and basis and period) or difference is None:
        return False
    try:
        magnitude = abs(int(round(float(difference))))
    except (TypeError, ValueError):
        return False
    return (str(target), str(basis), str(period), magnitude) in reported


def _structural_checks(structural: list[dict], locale: str, covered: set[_Assertion],
                       rows: list[dict] | None = None,
                       template_def: dict | None = None,
                       live: bool = False) -> list[dict]:
    """Failed template-structure relations as review items (from the structural stage).

    Only ``fail`` rows become checks: a ``skipped`` row means the relation could not be
    evaluated because a participant was never extracted, which is a coverage fact, not a
    defect. A relation is left out only when a card above ALREADY REPORTS THE SAME DIFFERENCE
    about the same target in the same column, so the analyst does not see one break twice —
    never merely because some card mentions the same target, which silenced two blocking
    breaks and a whole standalone column (see ``_relation_reported_elsewhere``).

    The fix action and the edited-inputs note are derived HERE rather than by the caller because
    the relation's ``details`` dict is what both need: carrying it out on the payload just so a
    later pass could re-read it would be the same data in two places.

    A GUARD is not an arithmetic relation and gets its own card — see ``_guard_check`` — and it is
    emitted whatever is in ``covered``: see ``_relation_reported_elsewhere``.

    AN ACCEPTANCE GOES STALE WHEN AN INPUT MOVES. ``live`` relations were evaluated from the rows as
    they now stand, so an edit or a remap moves the figures the evidence is taken over — the total
    and every component, or each figure a guard read. A relation served as STORED cannot move, so
    the figures its edited or re-mapped lines show now go into its evidence (``inputs_now``), and an
    acceptance made before the edit reads stale there too.
    """
    from app.services import judgement
    from app.services.rollups import node_labels

    def L(s: str) -> str:
        return _t(s, locale)

    labels = node_labels(template_def, locale) if template_def else {}
    out: list[dict] = []
    for res in structural:
        d = res.get("details") or {}
        if res.get("status") != "fail":
            continue
        # THE GUARD BRANCH COMES FIRST, AND NO SUPPRESSION TEST RUNS BEFORE IT. `covered` used to be
        # tested one line above this branch, and for sign_expectation `details.target` is
        # `violations[0]["key"]` (services/structural_checks.py::_guard_slot) — derived from the
        # FIGURES. So a run that mis-signed one more line could move the guard's target onto
        # bs_total_assets, which the balance card owns, and the whole guard card vanished from the
        # queue: the reviewer's acceptance was then reported as orphaned under "corrected, or no
        # longer raised" while the rulebook rule was failing on two lines and nothing anywhere showed
        # it. Whether a card EXISTS may not be decided by a figure-derived field.
        edited = _structural_inputs_edited(d, rows or [], locale, live)
        if res.get("kind") == "guard" or d.get("guard"):
            card = {**_guard_check(res, d, locale, live), **edited}
            if edited["inputs_edited"] and not live:
                card["evidence"] = {**card["evidence"], "inputs_now": _inputs_now(
                    edited["inputs_edited_keys"], rows or [], d)}
            out.append(card)
            continue
        if _relation_reported_elsewhere(res, covered):
            continue
        expected, actual = float(res.get("expected") or 0), float(res.get("actual") or 0)
        suspect = d.get("sign_suspect")
        calc = [[L("Reported"), f"{actual:,.0f}", False],
                [L("Sum of template components"), f"{expected:,.0f}", True],
                [L("Difference"), f"{actual - expected:,.0f}", False]]
        calc += [[k, f"{float(v):,.0f}", False]
                 for k, v in (d.get("component_values") or {}).items()]
        # THE COMPONENTS TAKEN AS ZERO, named on the card: the figures beside them read 0 because
        # the filing does not print those lines, not because a 0 was read.
        zeros = [str(k) for k in (d.get("assumed_zero") or [])]
        fix = L("The reported figure does not equal the components the template says it is made "
                "of, so a value is on the wrong line. Check the components and the total "
                "against the document.")
        if suspect:
            fix = f"{fix} {L('Flipping the sign of')} {suspect} {L('would make it balance.')}"
        out.append({
            "id": f"chk-structural-{res.get('rule_id')}-{res.get('scope_key')}",
            "type": "structural", "icon": "≠",
            "title": L("Figure does not equal its template components"),
            "where": f"{d.get('target')} · {res.get('scope_key')}",
            "severity": L("Check failed"), "tone": "high",
            "delta": f"{actual - expected:,.0f}", "target": d.get("target") or "",
            # The total AND its components: the card prints every component's figure and tells the
            # analyst to check them, so each of those lines is named by this finding.
            "names": [k for k in [d.get("target") or "", *(d.get("components") or [])] if k],
            "calc": calc, "fix": fix,
            # WHAT THE RELATION ASSERTS, and ONLY that: the target, the operator and the components,
            # in declared order (order carries the signs for a `diff`). An authored identity id is
            # free text, so two rulebook entries can share one; with only {rule_id, scope, target} in
            # the subject, run 1 failing entry A and run 2 failing entry B served B as 'stale' under
            # A's reviewer and A's reason. Every field here is DECLARED by the template or the
            # rulebook and moves only when the rule is re-authored — which is exactly when an
            # acceptance made against what the rule used to assert should detach.
            #
            # `rule_id` is NOT here, for the same reason it left the guard subject (see
            # `_guard_check`): `structural_checks._unique` disambiguates a repeated authored id by
            # appending the entry's 1-based ORDINAL, which is a fact about POSITION in the rulebook.
            # Deleting an unrelated entry that shared the id renumbers a byte-identical, still-failing
            # relation from `dup#2` to `dup`, and a positional identity would then report that
            # acceptance as "corrected, or no longer raised". The id stays on the card's `id` and
            # `where`, which is what the screen and coverage's per-rule alarms key on.
            # Nothing derived from the figures may go in either: see `_guard_check`.
            "subject": {"k": "structural",
                        "scope": str(res.get("scope_key") or ""),
                        "target": str(d.get("target") or ""),
                        "op": str(d.get("op") or ""),
                        "components": [str(c) for c in (d.get("components") or [])]},
            "evidence": {
                "actual": judgement.q(actual), "expected": judgement.q(expected),
                "diff": judgement.q(actual - expected),
                "components": {k: judgement.q(float(v))
                               for k, v in (d.get("component_values") or {}).items()},
                "sign_suspect": suspect or None,
                # Shown on the card now, so it is part of what a reviewer judged. Only when there
                # are any: a card with none keeps the digest it was accepted under.
                **({"assumed_zero": zeros} if zeros else {}),
                # A stored relation's edited inputs, as they now stand (see the docstring). Only
                # when there are any, for the same reason.
                **({"inputs_now": _inputs_now(edited["inputs_edited_keys"], rows or [], d)}
                   if edited["inputs_edited"] and not live else {}),
            },
            "assumed_zero": [{"key": k, "label": labels.get(k, k)} for k in zeros],
            "assumed_zero_note": _assumed_zero_note(zeros, labels, locale) if zeros else "",
            "fix_action": _flip_sign_action(res, rows or [], template_def, locale),
            **edited,
        })
    return out


def _inputs_now(keys: list[str], rows: list[dict], d: dict) -> dict[str, int | None]:
    """The figure each named line shows now in the relation's column, quantized like every figure
    a digest is taken over."""
    from app.services import judgement

    basis, period = d.get("basis") or "consolidated", d.get("period_label") or "current"
    return {k: judgement.q(_row_value(rows, k, basis, period)) for k in sorted(keys)}


def _accounting_checks(rows: list[dict], reconciliation: list[dict], locale: str,
                       structural: list[dict] | None = None,
                       template_def: dict | None = None,
                       stats: dict | None = None,
                       cross_check: "_CrossCheck | None" = None,
                       structural_live: bool = False) -> list[dict]:
    """Failed accounting validations for the review queue (Req 11): the balance-sheet
    identity, note→face ties, the template's structural relations, and — since the face now
    carries the COMPUTED figure for every calculated line — what the document printed instead.
    Computed from the real extracted values.

    Each check also carries a locale-free ``subject`` (WHAT is being asserted) and ``evidence``
    (the figures asserted about it), because only the builder knows the semantics. They are what a
    human judgement is keyed on — see services/judgement.py for why that is not the check id.

    ``stats`` is an out-parameter for one quantity the caller cannot recompute without repeating
    this function's work: how many failed relations were suppressed because their target already
    has its own check. The coverage panel needs it, and deriving it from a second pass over the
    same rows is exactly the two-places-computing-one-count bug.

    Every check also carries ``names``: the canonical keys of the extracted lines the card actually
    indicts. Only the builder knows them — the balance identity names both sides (the section
    subtotals when a side was reconstructed from them), a guard names every line in its violation
    set, a note tie names every face line that did not tie — and the review header's third tile
    counts the lines NOT in any of them, so a second pass guessing at this list from the outside is
    the two-places-computing-one-count bug again.
    """
    from app.services import judgement

    def L(s: str) -> str:
        return _t(s, locale)

    checks: list[dict] = []
    a, e, derived, sides = _balance_sides(rows, "consolidated", "current")
    if a is not None and e is not None and abs(a - e) > 1:
        checks.append({
            "id": "chk-balance", "type": "balance", "icon": "≠",
            "title": L("Balance sheet does not balance"), "where": L("Balance sheet identity"),
            "severity": L("Check failed"), "tone": "high", "delta": f"{a - e:,.0f}",
            "target": "bs_total_assets",
            # BOTH sides, and the subtotals a reconstructed side was read from: the card prints
            # each of those figures, so each of those lines has a finding against it.
            "names": sides,
            "calc": [
                [L("Total assets"), f"{a:,.0f}", False],
                [L("Total equity and liabilities"), f"{e:,.0f}", True],
                [L("Difference"), f"{a - e:,.0f}", False],
            ] + ([[L("Totals derived from the section subtotals"), "", False]] if derived else []),
            "fix": L("Assets do not equal equity plus liabilities. Check the extracted totals "
                     "and their components against the document."),
            # basis/period are recorded explicitly even though this check is hardcoded to the
            # consolidated current column today: if it ever runs per basis, an existing acceptance
            # stays pinned to the pair it was made on instead of silently widening to cover both.
            "subject": {"k": "balance", "basis": "consolidated", "period": "current"},
            # `derived` is on the card ("Totals derived from the section subtotals"), so it is part
            # of what the human judged — the same difference reached from printed totals is a
            # different claim from one reached from reconstructed ones.
            "evidence": {"assets": judgement.q(a), "eqliab": judgement.q(e),
                         "diff": judgement.q(a - e), "derived": bool(derived)},
        })
    # The statement of changes in equity must END where the balance sheet says equity stands.
    # It is the one relation that crosses two statements, and it is worth checking precisely
    # because the two are extracted by completely different paths — a matrix reader and a
    # two-column reader — so agreement is real evidence rather than a restatement.
    eq_close, bs_equity = _equity_closing(rows, "consolidated"), _row_value(
        rows, "bs_equity__total_equity")
    if eq_close is not None and bs_equity is not None and abs(eq_close[1] - bs_equity) > 1:
        checks.append({
            "id": "chk-equity-closing", "type": "equity_tie", "icon": "≠",
            "title": L("Equity statement does not close at the balance sheet's equity"),
            "where": L("Statement of changes in equity"),
            "severity": L("Check failed"), "tone": "high",
            "delta": f"{eq_close[1] - bs_equity:,.0f}", "target": "bs_equity__total_equity",
            # BOTH lines: the balance sheet's equity total AND the equity statement's closing row.
            # The comment here used to say the closing row "is a matrix row, not one of `rows`",
            # which was false — `_equity_closing` iterates `_matrix_rows(rows, basis)`, which FILTERS
            # `rows`, so the row it returns IS one of them. The card prints that row's caption and its
            # figure and tells the analyst to check it, and the header tile was counting it as "a line
            # with no finding" while this card indicted it. It is named by canonical_key when it has
            # one and by its printed caption otherwise, which is the only handle an unmapped matrix
            # row has (see `_build_review`, which matches rows on either).
            "names": sorted({"bs_equity__total_equity", eq_close[2]} - {""}),
            "calc": [
                [eq_close[0], f"{eq_close[1]:,.0f}", False],
                [L("Total equity per the balance sheet"), f"{bs_equity:,.0f}", True],
                [L("Difference"), f"{eq_close[1] - bs_equity:,.0f}", False],
            ],
            "fix": L("The closing balance of the equity statement should equal total equity on "
                     "the balance sheet. Check both figures against the document."),
            "subject": {"k": "equity_tie", "basis": "consolidated", "period": "current"},
            # The CAPTION of the row taken as the closing balance is on the card (it is the first
            # calc row's label), so it is fingerprinted: a re-run that picks a DIFFERENT closing row
            # carrying the same figure is a different claim, and it used to keep the acceptance
            # silently. Normalized, because re-parsing a page legitimately shifts a caption's
            # spacing and that is not a different row. It is evidence and not subject: which row
            # closes the statement is a figure-level fact this check discovers, not the thing being
            # asserted, so a change means "come look again" rather than "different finding".
            "evidence": {"closing_label": judgement.norm(eq_close[0]),
                         "closing": judgement.q(eq_close[1]),
                         "bs_equity": judgement.q(bs_equity),
                         "diff": judgement.q(eq_close[1] - bs_equity)},
        })
    # NOTE-TIE CARDS ARE NOT RAISED. A note that does not sum to the face figure it supports is
    # still reconciled and still lowers note_link confidence (stages/reconcile), and the
    # ReconciliationReport still records every untied face line — what is gone is the review-queue
    # CARD. On a real filing the queue filled with them: a cited note is very often an analysis,
    # segment or commitments table rather than a decomposition, and each one that failed to tie
    # arrived as a finding an analyst had to dismiss. Removed at the user's request rather than
    # tuned, so nothing here half-raises them.
    # What the cards above ALREADY TELL THE READER, not merely which targets they mention. The two
    # are different questions and were answered by one bare-string set, which is how a 2,500 break
    # came to be silenced by a card asserting 1,000 about the same line.
    reported = _reported_assertions(checks)
    checks += _structural_checks(structural or [], locale, covered=reported,
                                 rows=rows, template_def=template_def, live=structural_live)
    if stats is not None:
        # Derived from the SAME `covered` set AND the same predicate the emitter used, in the same
        # call: `_structural_checks` drops a failed relation whose target already has its own check,
        # so coverage.failed can legitimately exceed the number of structural cards. Counting it
        # anywhere else — or with a second expression of "was this suppressed" — is how the panel
        # starts lying, and it did: this sum counted a dropped GUARD as reported elsewhere while no
        # card anywhere reported it.
        stats["failed_reported_elsewhere"] = sum(
            1 for res in (structural or []) if _relation_reported_elsewhere(res, reported))
    # Before the calculated path, so its assertions are in the set that path is tested against: a
    # containment gap and a template rollup on the same line in the same column are the same
    # difference, and the reader needs it once.
    checks += _containment_checks(rows, locale, template_def)
    # The assertions are taken here — AFTER the relations, because a relation card is exactly what
    # legitimately covers a calculated line's mismatch: a rollup relation and a calculated line's
    # mismatch are the same arithmetic over the same components, so their assertions coincide and the
    # second card would restate the first.
    checks += _calculated_checks(rows, template_def, locale,
                                 asserted=_reported_assertions(checks),
                                 cross_check=cross_check)
    return checks


def _calculated_checks(rows: list[dict], template_def: dict | None, locale: str,
                       asserted: set[_Assertion],
                       cross_check: "_CrossCheck | None" = None) -> list[dict]:
    """ONE review item for the template's CALCULATED lines: the document printed a subtotal that its
    own components do not come to.

    The face now shows the COMPUTED figure, so the printed one has to be accounted for somewhere.
    Either a component is mis-mapped or missing, or the filing's own arithmetic is being read
    wrongly — either way this card says what was printed instead. It is the third of the three
    things this queue reports: a section subtotal that does not match the extracted values.

    THERE USED TO BE A SECOND FINDING HERE, ``uncomputed`` — a calculated line with no extracted
    components at all, whose printed figure is therefore on the face unverified. That is a coverage
    fact rather than a defect (nothing disagrees with anything), so it is no longer a card; see the
    ``if not c.computable`` branch below for where the reader is told instead.

    A mismatch reports a difference, so it yields only to a card that reports THE SAME difference
    about the same line in the same column (``asserted``). Under an earlier target-keyed rule a
    balance card asserting 100 on total assets deleted a 250 break between that printed subtotal and
    its own components — a different fact, on no card, in no counter. The relation card for the same
    line does still cover it: a rollup relation and a calculated line's mismatch are the same
    arithmetic over the same components, so their assertions coincide. Nothing here is counted
    anywhere — ``failed_reported_elsewhere`` sums relations only — so a calculated card dropped in
    error leaves no trace on the screen at all, which is why the test is the strict one.

    IT OFFERS NO MECHANICAL FIX, deliberately: writing the PRINTED figure over the computed subtotal
    would close the card while hiding the mis-mapped, missing or double-counted component that caused
    it. That is the anti-fix — it makes the symptom disappear and leaves the defect — so no button is
    offered and nobody may re-add one.
    """
    def L(s: str) -> str:
        return _t(s, locale)

    from app.services import judgement
    from app.services.rollups import node_labels

    if not template_def:
        return []
    names = node_labels(template_def, locale)
    out: list[dict] = []
    groups: dict[str, list[dict]] = {}
    for r in rows:
        k = r.get("canonical_key")
        if k:
            groups.setdefault(k, []).append(r)
    # BOTH COLUMNS. A printed prior-year subtotal its own components do not come to is the same
    # finding as a current-year one, and it was checked nowhere: this ran for the current column
    # only, and no other check compares a prior-year profit-and-loss or cash-flow subtotal with its
    # components. Each column is evaluated from its own figures (`_calculated` per period), and the
    # period travels in the card's subject, so an acceptance on one column never covers the other.
    for basis, period in (("consolidated", "current"), ("consolidated", "prior"),
                          ("standalone", "current"), ("standalone", "prior")):
        calc = _calculated(rows, template_def, basis, period, locale)
        if not any(c.components for c in calc.values()):
            continue
        # Only report on a basis the document actually presented.
        if not any(_basis_values(r, basis) for r in rows):
            continue
        check = cross_check or _CrossCheck()
        for key, c in calc.items():
            if c.cycle:
                continue
            # THE MASTER DECIDES WHETHER THIS LINE'S PRINTED SUBTOTAL GETS A VOTE. A line left out
            # is still computed and published; what it loses is the comparison card.
            if not check.compares(key):
                continue
            reported = _concept_value(groups.get(key, []), basis, period)
            label = names.get(key, key)
            where = f"{label} · {basis}/{period}"
            parts = [[comp.label,
                      "—" if comp.contribution is None else f"{comp.contribution:,.0f}", False]
                     for comp in c.components]
            if not c.computable:
                # NO CARD. A subtotal whose components were never extracted is a COVERAGE
                # fact, not a defect: nothing disagrees with anything, and the printed figure is
                # served as the face shows it. It used to raise 'Printed subtotal could not be
                # verified', which is a true sentence and not one of the three things this queue
                # is for — and it competed for attention with the subtotals that genuinely do
                # not match. What the line still carries is its own inspector note saying the
                # figure is unverified, and the coverage band still reports the relation as
                # unevaluated, which is where an un-checkable relation belongs.
                continue
            if reported is None:
                continue            # computed cleanly and the document never printed it: fine
            diff = c.value - reported
            if abs(diff) <= check.tolerance:
                continue            # the printed figure and the components agree
            mismatch = {
                # The current column keeps the id it always had; the client keys its expanded card
                # on the id, and an open card should stay open across this change.
                "id": (f"chk-calc-{basis}-{key}" if period == "current"
                       else f"chk-calc-{basis}-{period}-{key}"),
                "type": "calculated_mismatch", "icon": "≠",
                "title": L("Printed subtotal differs from its components"),
                "where": where, "severity": L("Check failed"), "tone": "high",
                "delta": f"{diff:,.0f}", "target": key,
                # The printed subtotal and every component the card lists beside it: the fix text
                # tells the analyst to check those components against the page.
                "names": [key, *(comp.canonical_key for comp in c.components
                                 if comp.canonical_key)],
                "calc": [[L("Printed in the document"), f"{reported:,.0f}", False],
                         [L("Computed from components"), f"{c.value:,.0f}", True],
                         [L("Difference"), f"{diff:,.0f}", False], *parts],
                "fix": L("The face shows the computed figure. The document printed a different "
                         "one, so a component is mis-mapped, missing, or double-counted — check "
                         "the components below against the page."),
                "subject": {"k": "calculated_mismatch", "key": key, "basis": basis,
                            "period": period},
                "evidence": {"reported": judgement.q(reported),
                             "computed": judgement.q(c.value),
                             "diff": judgement.q(c.value - reported),
                             "components": {comp.canonical_key: judgement.q(comp.contribution)
                                            for comp in c.components}},
            }
            # Built first and then tested, so what is compared is WHAT THIS CARD SAYS, read by the
            # same function that read it off every card above — not a second expression of the same
            # tuple that could drift from the one on screen. `_assertion_of` returns None if the card
            # ever stops declaring all three, and None is in no set, so the card is served.
            if _assertion_of(mismatch) not in asserted:
                out.append(mismatch)
    return out


# --- Rows swept into an Others line, and two readings of one figure that disagree ---------------
#
# Two more things the queue reports, each a figure published with nothing else to raise it:
#
# * A SWEPT ROW. The residual stage places a printed row no concept claimed in its section's Others
#   line, and the section still ties — so no arithmetic card ever fires, and a row whose caption is
#   a variant missing from a dedicated concept's aliases sits in Others with nothing on any screen
#   but a 50% badge. One card per Others line that received swept rows, listing each row with the
#   re-map control the unmapped card uses, so a row with a proper line can be moved to it. A
#   printed "Other …" caption that matched its own bucket exactly (`reported_other`) is the filing's
#   own Others line, not a leftover, and is not listed.
# * A CONFLICT. The model's figure stands where it answered (that is the product decision), and two
#   cases leave a different figure for the same slot on the record: the configured note reading
#   read another amount (`llm_note_route_disagree:<model>:<note>`), or the model's citation replaced
#   the figure printed on the face (`line_item_llm_displaced_printed:<printed>`). Both were row
#   flags nothing read. Each is a card naming both figures and where each was read, opening the
#   line.
#
# Note-tie cards stay retired: they were removed at the user's request, and nothing here raises one.
_SWEPT_TYPES = frozenset({"swept"})
_CONFLICT_TYPES = frozenset({"readings_disagree", "model_replaced_printed"})
_REPORTED_OTHER = "reported_other"
_DISAGREE_FLAG = "llm_note_route_disagree:"
# The model's cited-row write and its prose write record a displaced printed figure under their
# own route names (`note_sourced._write`, `LineItemLlmStage._write_prose`).
_DISPLACED_FLAGS = ("line_item_llm_displaced_printed:", "prose_value_displaced_printed:")


def _amount(text) -> Decimal | None:
    """A figure as written in a flag or a served value, or None when it is not one."""
    try:
        return Decimal(str(text).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _shown(d: Decimal | None) -> str:
    """A conflict figure as the card prints it: thousands separated, every printed decimal kept.
    The two readings can differ below the whole unit, so they are not rounded the way an
    arithmetic card's are."""
    if d is None:
        return "—"
    return f"{d:,f}" if d != d.to_integral_value() else f"{d.to_integral_value():,f}"


def _statement_of_keys(template_def: dict | None) -> dict[str, str]:
    """canonical key → the template statement it is printed on, for the Workspace link."""
    out: dict[str, str] = {}
    for stmt in (template_def or {}).get("statements", []):
        pending = list(stmt.get("sections") or [])
        while pending:
            node = pending.pop()
            if node.get("canonical_key"):
                out.setdefault(node["canonical_key"], stmt.get("type", ""))
            pending.extend(node.get("children") or [])
    return out


def _row_figures(r: dict, basis: str) -> tuple[Decimal | None, Decimal | None]:
    """The row's own (current, prior) figures for one basis."""
    cur = prior = None
    for v in r.get("values") or []:
        if v.get("basis") != basis:
            continue
        if v.get("period_label") == "current" and cur is None:
            cur = _amount(v.get("value"))
        elif v.get("period_label") == "prior" and prior is None:
            prior = _amount(v.get("value"))
    return cur, prior


def _swept_checks(rows: list[dict], template_def: dict | None, locale: str) -> list[dict]:
    """One card per Others line that received swept rows: each row, its page, both figures, and
    the re-map control that moves it to its proper line."""
    from app.services import judgement
    from app.services.rollups import node_labels

    def L(s: str) -> str:
        return _t(s, locale)

    labels = node_labels(template_def, locale) if template_def else {}
    stmt_of = _statement_of_keys(template_def)
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        key = r.get("canonical_key")
        if not key or r.get("mapping_method") != "residual":
            continue
        if _REPORTED_OTHER in (r.get("flags") or []):
            continue
        by_key.setdefault(key, []).append(r)
    out: list[dict] = []
    for key, swept in by_key.items():
        label = labels.get(key, key)
        listed: list[dict] = []
        evidence_rows: dict[str, str] = {}
        for r in swept:
            bases = [b for b in ("consolidated", "standalone") if _basis_values(r, b)]
            basis = bases[0] if bases else "consolidated"
            cur, prior = _row_figures(r, basis)
            first = next((v for v in (r.get("values") or []) if v.get("basis") == basis),
                         (r.get("values") or [{}])[0])
            src = _prov_label(first.get("provenance"))
            listed.append({"row_ref": _row_ref(r), "label": r.get("source_label") or "",
                           "src": src, "source": first.get("provenance"), "basis": basis,
                           "v1_display": _shown(cur), "v2_display": _shown(prior),
                           "remap": _remap_offer(r, locale)})
            evidence_rows[f"{judgement.norm(r.get('source_label'))} · {src}"] = \
                f"{_shown(cur)} / {_shown(prior)}"
        out.append({
            "id": f"chk-swept-{key}", "type": "swept", "icon": "Σ",
            "title": L("Rows swept into an Others line"),
            "where": label, "severity": L("Swept"), "tone": "med",
            "delta": str(len(listed)), "target": key,
            # The Others line: the card is about what it holds.
            "names": [key],
            "calc": [[L("Others line"), label, False],
                     [L("Rows swept here"), str(len(listed)), True]],
            "fix": L("These printed rows matched no line of their own, so they were placed in "
                     "this Others line. Move each row that has a proper line to it; a row that "
                     "really is an other item can stay."),
            "swept_rows": listed,
            "line": ({"basis": listed[0]["basis"], "statement": stmt_of[key], "target": key}
                     if listed and stmt_of.get(key) else None),
            "subject": {"k": "swept", "key": key},
            "evidence": {"rows": evidence_rows},
        })
    return out


def _note_pages_holding(notes: list[dict], amount: Decimal, basis: str, period: str) -> list[str]:
    """The pages of the note rows that print ``amount`` in this column, for the note reading's
    side of a disagreement — its flag carries the figure and not where it was read."""
    pages: list[str] = []
    for note in notes or []:
        for row in note.get("rows") or []:
            for v in row.get("values") or []:
                if v.get("basis") != basis or v.get("period_label") != period:
                    continue
                if _amount(v.get("value")) == amount:
                    src = _prov_label(v.get("provenance"))
                    if src not in pages:
                        pages.append(src)
    return pages


def _model_slots(r: dict) -> list[tuple[str, str]]:
    """The (basis, period) slots the model wrote on this row, in the order it wrote them — its
    derivation records one entry per slot it answered."""
    slots: list[tuple[str, str]] = []
    for slot, d in (r.get("derivation") or {}).items():
        method = str((d or {}).get("method") or "")
        if not (method.startswith("line_item_llm") or method == "prose_sourced"):
            continue
        basis, _, period = str(slot).partition(":")
        if basis and period:
            slots.append((basis, period))
    return slots


def _value_of(r: dict, basis: str, period: str) -> dict | None:
    return next((v for v in (r.get("values") or [])
                 if v.get("basis") == basis and v.get("period_label") == period), None)


def _face_pages_of(pages: list[dict] | None, statement: str | None) -> list[str]:
    """The face pages the classifier gave a statement, as cards print a page — where a figure the
    model displaced was printed when the row no longer carries its face provenance."""
    out: list[str] = []
    for p in pages or []:
        if not statement or p.get("statement") != statement:
            continue
        if str(p.get("kind") or "").rsplit(".", 1)[-1].lower() != "face":
            continue
        label = f"p.{p.get('printed_page') or int(p.get('index') or 0) + 1}"
        if label not in out:
            out.append(label)
    return out


def _conflict_checks(rows: list[dict], template_def: dict | None, locale: str,
                     notes: list[dict] | None = None,
                     pages: list[dict] | None = None) -> list[dict]:
    """The two conflict cards of the flag contract, per row and slot. See the block comment."""
    from app.services.rollups import node_labels

    def L(s: str) -> str:
        return _t(s, locale)

    labels = node_labels(template_def, locale) if template_def else {}
    stmt_of = _statement_of_keys(template_def)
    out: list[dict] = []
    for r in rows:
        key = r.get("canonical_key")
        if not key:
            continue
        flags = r.get("flags") or []
        label = labels.get(key, key)
        line_stmt = stmt_of.get(key)
        # TWO READINGS DISAGREE: one flag per slot, `<model>:<note>`. The slot is the one still
        # holding the model's figure; where none does, the figure on the line has since changed and
        # the disagreement the flag recorded is no longer on screen.
        taken: set[tuple[str, str]] = set()
        for f in flags:
            if not f.startswith(_DISAGREE_FLAG):
                continue
            model_txt, _, note_txt = f[len(_DISAGREE_FLAG):].partition(":")
            model, note = _amount(model_txt), _amount(note_txt)
            if model is None or note is None or model == note:
                continue
            slot = next(((v.get("basis"), v.get("period_label")) for v in (r.get("values") or [])
                         if (v.get("basis"), v.get("period_label")) not in taken
                         and _amount(v.get("value")) == model), None)
            if slot is None:
                continue
            taken.add(slot)
            basis, period = slot
            held = _value_of(r, basis, period) or {}
            note_pages = _note_pages_holding(notes or [], note, basis, period)
            out.append({
                "id": f"chk-disagree-{basis}-{period}-{_row_ref(r)[:12]}",
                "type": "readings_disagree", "icon": "≠",
                "title": L("Two readings disagree"),
                "where": f"{label} · {basis}/{period}", "severity": L("To check"), "tone": "high",
                "delta": _shown(model - note), "target": key, "names": [key],
                "calc": [[L("The model's figure, on the line"), _shown(model), True],
                         [L("Read on"), _prov_label(held.get("provenance")), False],
                         [L("The configured note reading"), _shown(note), False],
                         [L("Read on"), ", ".join(note_pages) or L("not recorded"), False],
                         [L("Difference"), _shown(model - note), False]],
                "fix": L("The model's answer and the note this line's configuration reads give "
                         "different figures, and the model's is on the line. Check both against "
                         "the document; if the note's figure is right, correct the line in the "
                         "Workspace."),
                "line": ({"basis": basis, "statement": line_stmt, "target": key}
                         if line_stmt else None),
                "subject": {"k": "readings_disagree", "key": key, "basis": basis,
                            "period": period, "row": _row_ref(r)},
                "evidence": {"model": f"{model:f}", "note": f"{note:f}"},
            })
        # THE MODEL REPLACED A PRINTED FIGURE: `<printed>` per slot it displaced, in the order the
        # model wrote its slots. Raised only where the printed and new amounts differ.
        printed = [p for p in (_amount(f.split(":", 1)[1]) for f in flags
                               if f.startswith(_DISPLACED_FLAGS)) if p is not None]
        if not printed:
            continue
        slots = _model_slots(r)
        if len(slots) != len(printed):
            # The flags cannot be paired with the slots, so no slot is claimed for any of them.
            slots = []
        # The face page is the one a slot the model did not write still points at — or the slot's
        # own when the stage kept the displaced provenance — and otherwise the statement's face
        # pages, since the model's write moved the provenance to the note it cited.
        kept = "line_item_llm_kept_displaced_provenance" in flags
        face = next((v.get("provenance") for v in (r.get("values") or [])
                     if (v.get("basis"), v.get("period_label")) not in set(_model_slots(r))
                     and v.get("provenance")), None)
        statement_pages = ", ".join(_face_pages_of(pages, line_stmt))
        calc: list[list] = []
        evidence: dict[str, str] = {}
        line_basis = None
        for i, figure in enumerate(printed):
            if slots:
                basis, period = slots[i]
                held = _value_of(r, basis, period) or {}
                now = _amount(held.get("value"))
                if now is None or now == figure:
                    continue
                line_basis = line_basis or basis
                where = f"{basis}/{period}"
                face_src = (_prov_label(held.get("provenance")) if kept
                            else _prov_label(face) if face
                            else statement_pages or L("not recorded"))
                calc += [[f"{L('Printed on the face')} · {where}", _shown(figure), False],
                         [L("Read on"), face_src, False],
                         [f"{L('The model replaced it with')} · {where}", _shown(now), True],
                         [L("Read on"), _prov_label(held.get("provenance")), False]]
                evidence[f"{where}:printed"] = f"{figure:f}"
                evidence[f"{where}:model"] = f"{now:f}"
                continue
            current = [_amount(v.get("value")) for v in (r.get("values") or [])]
            if figure in current:
                continue
            calc.append([L("Printed on the face"), _shown(figure), False])
            evidence[f"printed:{i}"] = f"{figure:f}"
        if not calc:
            continue
        if not slots:
            for v in r.get("values") or []:
                where = f"{v.get('basis')}/{v.get('period_label')}"
                line_basis = line_basis or v.get("basis")
                calc += [[f"{L('On the line now')} · {where}", _shown(_amount(v.get("value"))),
                          True],
                         [L("Read on"), _prov_label(v.get("provenance")), False]]
        out.append({
            "id": f"chk-replaced-{_row_ref(r)[:12]}", "type": "model_replaced_printed",
            "icon": "≠", "title": L("The model replaced a printed figure"),
            "where": f"{label} · {r.get('source_label') or ''}",
            "severity": L("To check"), "tone": "high",
            "delta": _shown(printed[0]), "target": key, "names": [key], "calc": calc,
            "fix": L("The model cited a note figure in place of the figure printed on the face "
                     "for this line. Check both against the document; if the printed figure is "
                     "right, correct the line in the Workspace."),
            "line": ({"basis": line_basis or "consolidated", "statement": line_stmt,
                      "target": key} if line_stmt else None),
            "subject": {"k": "model_replaced_printed", "key": key, "row": _row_ref(r)},
            "evidence": evidence,
        })
    return out


# --- Coverage contract, presented ------------------------------------------------------------
# NOTHING NEW IS PERSISTED. The relations are evaluated again from the served rows on every read
# (`_structural_for_run`), so an edit or a remap reaches them, and services/coverage.py turns them
# into the report. `run.result["structural"]` — every relation as the pipeline evaluated it at
# extraction, written once by routes/extractions.py — stays on the run as that run's history, and is
# what is served only when the run's own configuration can no longer be loaded. A stored snapshot
# of the report would be a second copy of numbers whose source is the rows, and it would drift from
# the failures the same response lists (an unknown skip reason deliberately routes to
# UNCLASSIFIED, so the taxonomy WILL gain entries).
#
# It is derived at the point it is SERVED, inside GET /documents/{id}/review rather than on an
# endpoint of its own: one fetch, one run. A separate endpoint could show run A's coverage above
# run B's findings, which is this module's own trap in miniature.
#
# ACCEPTING A FINDING NEVER CHANGES COVERAGE. A failed relation stays failed:1 while its finding
# reads "accepted". Judgement is about findings; coverage is about what was evaluable. Collapsing
# the two would rebuild the trap coverage.py exists to prevent.
_COVERAGE_STATUS_LABELS = {
    "UNVALIDATED": "Nothing verified", "PARTIAL": "Partly verified", "FAILED": "Failed",
    "PASSED": "Fully verified", "ABSENT": "Not in this filing", "NOT_READ": "Not read",
}

# Buckets in the order a reader should meet them: recoverable first, structurally unrecoverable
# next, authoring defects after that, and the one bucket outside the denominator last. Only
# buckets PRESENT in the report are served — a zero row invites the reader to average them.
_COVERAGE_SKIP_ORDER = ("NOT_READ", "INPUT_ABSENT", "SIGNS_NOT_ESTABLISHED", "TAUTOLOGICAL",
                        "NO_REPORTED_SUBTOTAL", "UNEVALUABLE_RULE", "UNCLASSIFIED",
                        "STATEMENT_ABSENT")
_COVERAGE_SKIPS = {
    # First, because it is the cheapest to recover: the pages are there, they were not read.
    "NOT_READ": ("Pages not read",
                 "counted — the statement's pages were not read on this run (left out of the "
                 "page selection, section switched off, or scanned with no OCR), so nothing on it "
                 "was checked"),
    "INPUT_ABSENT": ("Inputs not extracted", "better extraction would recover these"),
    "SIGNS_NOT_ESTABLISHED": ("Signs not established",
                              "the inputs are there, but neither the rulebook nor the filing says "
                              "which way this section's figures are signed (its costs are not "
                              "printed in parentheses), so adding them would not be the "
                              "template's arithmetic"),
    "TAUTOLOGICAL": ("Fed by a derived value",
                     "fed by a derived value — cannot fail, however good extraction gets"),
    "NO_REPORTED_SUBTOTAL": ("No printed subtotal",
                             "the filing prints no subtotal to reconcile against"),
    "UNEVALUABLE_RULE": ("Rule cannot run as authored",
                         "the rule cannot run as authored — an authoring defect, not an "
                         "extraction gap"),
    "UNCLASSIFIED": ("Unclassified skip reason", "a new skip reason nobody has classified"),
    "STATEMENT_ABSENT": ("Statement not in this filing",
                         "not counted — this filing has no such statement"),
}
_COVERAGE_ALARMS = {
    "BLOCKING_RULE_UNENFORCEABLE": (
        "Blocking rule cannot be enforced",
        "declared blocking and cannot run as authored, so it fires on no filing — this filing "
        "was never checked against it."),
    "STATEMENT_NOT_READ": (
        "Statement not read",
        "this statement's pages were not read on this run, so none of its relations could be "
        "checked. The filing may well print it: read its pages to check it."),
    "UNVALIDATED": (
        "Statement proved nothing",
        "every relation declared for this statement was skipped, so it has no failures and has "
        "proved nothing."),
    "TAUTOLOGICAL_EXCEEDS_EVALUATED": (
        "Mostly checking its own arithmetic",
        "more relations were fed by derived values than were actually evaluated, so the "
        "validation layer is largely confirming its own arithmetic."),
    "PIPELINE_DEFECT": (
        "Pipeline defect",
        "a rule that needs nothing of the filing still could not be run, so this is a defect in "
        "the pipeline or the rulebook rather than a fact about the document."),
}
_COVERAGE_UNAVAILABLE = {
    "not_extracted": "This document has not been extracted, so no relation has been evaluated.",
    "no_template": "No template was attached to this run, so structural validation never ran.",
    "no_relations": "A template was attached but it declares no relation for this filing, so "
                    "nothing was checked. That is an authoring gap, not a clean result.",
    "sample": "The seeded sample project carries no structural validation run.",
}


def _coverage_unavailable(reason: str, locale: str) -> dict:
    """Coverage stated as unavailable, never rendered as zeros. "0 of 0 relations evaluated" is
    the exact misread services/coverage.py exists to prevent, and 0% is worse."""
    return {"available": False, "reason": reason,
            "reason_label": _t(_COVERAGE_UNAVAILABLE[reason], locale)}


def _structural_for_run(session: Session, run, rows: list[dict] | None = None,
                        template_def: dict | None = None) -> tuple[list[dict], bool]:
    """``(the run's structural relations, whether they were evaluated from its rows)``.

    EVALUATED FROM THE SERVED ROWS, with the template and the line-item set the run was pinned to —
    the inputs the structural stage had, read back: ``structural_checks.items_of_rows`` turns the
    rows into the line items the stage evaluated, and the statements this run did not read are
    named from its unread pages and switched-off sections as the stage named them. On a run nobody
    has touched this gives back exactly the relations the stage stored. After an edit or a remap it
    gives the relations of the figures on screen, so a correction updates the cards, the coverage
    band and the export caption at once, and a card whose inputs moved carries the new figures.

    ``run.result["structural"]`` is never written: it is what the pipeline found at extraction, kept
    as the run's history. It is served instead — with ``False`` — when the run's configuration can
    no longer be loaded (a stored template or set today's schema refuses, or a pinned set that is
    gone), because evaluating without the rulebook would drop its identities, guards and section
    reconciliations and report the remainder as the run's coverage.

    ``rows`` are the served rows (``_served_rows``) and ``template_def`` the run's template, when the
    caller already has them.
    """
    from app.schemas.loader import load_template
    from app.services.structural_checks import evaluate_structure, items_of_rows
    from app.services.unread_pages import statements_not_read

    stored = list((run.result or {}).get("structural") or [])
    template_def = template_def if template_def is not None else _template_for_run(session, run)
    if template_def is None:
        return stored, False
    ontology = None
    if _run_line_item_version_id(run):
        ontology, why = _run_rulebook(session, run)
        if ontology is None:
            logger.warning("structural relations of run %s served as stored: %s",
                           getattr(run, "id", ""), why)
            return stored, False
    try:
        template = load_template(template_def)
    except Exception as exc:  # noqa: BLE001 — a stored template that no longer loads
        logger.warning("structural relations of run %s served as stored: template %s",
                       getattr(run, "id", ""), type(exc).__name__)
        return stored, False
    rows = _served_rows(run) if rows is None else rows
    unread = list(run.result.get("unread_pages") or [])
    # The stage evaluates nothing for a run with neither a row nor an unread page.
    if not (any((r.get("mapping_method") or "") != "supplemental" for r in rows) or unread):
        return [], True
    items = items_of_rows(rows)
    not_read = statements_not_read(unread, (run.options or {}).get("sections_off"),
                                   run.result.get("pages") or [])
    report = evaluate_structure(template, items, ontology=ontology, not_read=not_read)
    return [r.model_dump(mode="json") for r in report.results], True


def _coverage_block(run, template_def: dict | None, locale: str,
                    structural: list[dict] | None = None, live: bool = False) -> dict:
    """The coverage report for a run, as labels and ordering over ``CoverageReport.as_dict()``.

    RECOMPUTES NO NUMBER: every integer and both rates come from the one existing spelling in
    services/coverage.py. This adds only localized labels, a reading order for the buckets and
    the alarms, and nothing else. ``failed_reported_elsewhere`` is filled in by ``_build_review``,
    which is the frame that has the `covered` set it must be derived from.

    The unavailable reasons are resolved from ``_run_template_id`` and ``run.result`` only, never
    by parsing ``run.logs`` — the run log keeps the forensic headline (StructuralStage still calls
    ``cov.headline()``, unchanged, over the same rows), and a payload built by scraping a log is a
    second parser of a format nobody versioned.

    ``_run_template_id`` is the SAME resolution the check builders use (``_template_for_run``).
    Reading ``run.template_version_id`` here while they read ``run.options`` let one response say
    "no template was attached to this run" directly above structural and uncomputed findings
    derived from that very template.

    ``structural`` is the relations the cards beside this band were built from — the ones
    ``_structural_for_run`` evaluated from the served rows (``live``) — so the band and the cards
    count the same evaluation. Without it, the relations the run stored.
    """
    from app.services.coverage import ALARM_UNENFORCEABLE, NOT_DECLARABLE, coverage

    if run is None or not run.result:
        return _coverage_unavailable("not_extracted", locale)
    # THE PAGES THIS RUN DID NOT READ travel with the coverage, whatever it says, so the export's
    # validation caption can name them from the same block the review screen is served.
    unread = list(run.result.get("unread_pages") or [])
    named = {"unread_pages": unread} if unread else {}
    if _run_template_id(run) is None:
        return {**_coverage_unavailable("no_template", locale), **named}
    rows = (run.result.get("structural") or []) if structural is None else structural
    if not rows:
        # Said loudly: a template WAS attached and it declares nothing for this filing. That is an
        # authoring gap, and rendering it as a clean sheet is the whole failure mode here.
        return {**_coverage_unavailable("no_relations", locale), **named}

    report = coverage(rows)
    served = report.as_dict()

    def status_label(status: str) -> str:
        return _t(_COVERAGE_STATUS_LABELS.get(status, status), locale)

    aggregate = {**served["aggregate"], "label": _t("All statements", locale),
                 "status_label": status_label(served["aggregate"]["status"])}
    statements = [{**cov, "label": _stmt_label(template_def, cov["statement"], locale),
                   "status_label": status_label(cov["status"])}
                  for cov in served["statements"]]
    # Ordered buckets first, then ANY bucket the report carries that this order list does not know
    # — a new taxonomy bucket must show up unlabelled rather than drop out of the skip list, or the
    # chips would stop totalling the `skipped` count printed beside them. Same reasoning as
    # coverage.py routing an unknown skip reason to UNCLASSIFIED instead of discarding it.
    present = served["aggregate"]["skips"]
    ordered = [b for b in _COVERAGE_SKIP_ORDER if b in present]
    skips = [{"bucket": bucket, "count": present[bucket],
              "label": _t(_COVERAGE_SKIPS[bucket][0], locale) if bucket in _COVERAGE_SKIPS
              else bucket,
              "meaning": _t(_COVERAGE_SKIPS[bucket][1], locale) if bucket in _COVERAGE_SKIPS
              else "",
              # STATEMENT_ABSENT is the only bucket outside the denominator: holding a cash flow
              # statement a standalone-only filing never had against its coverage would make every
              # such filing look incomplete.
              "counts_in_denominator": bucket not in NOT_DECLARABLE}
             for bucket in [*ordered, *sorted(set(present) - set(ordered))]]

    def alarm(a: dict) -> dict:
        code = str(a.get("code") or "")
        # An alarm code with no entry here shows its raw code rather than being hidden: an
        # unfamiliar token on screen is the signal to add a label, and a dropped alarm is a
        # missing warning.
        label, text = _COVERAGE_ALARMS.get(code, (code, code))
        return {"code": code, "label": _t(label, locale), "rule_id": a.get("rule_id"),
                "statement": a.get("statement"), "text": _t(text, locale),
                # An unenforceable blocking rule is the one alarm that names an assurance the run
                # claims and does not have; coverage.py's raw English `note` is not served.
                "assurance_gap": code == ALARM_UNENFORCEABLE}

    unenforceable = report.unenforceable()
    return {
        "available": True,
        "run_id": run.id,
        "engine_version": run.engine_version,
        # WHEN THESE RELATIONS WERE EVALUATED: from the figures as they now stand ("rows"), or as the
        # pipeline evaluated them at extraction ("extraction"), which is served only when the run's
        # configuration can no longer be loaded.
        "evaluated_from": "rows" if live else "extraction",
        "aggregate": aggregate,
        "statements": statements,
        "skips": skips,
        # THE PASSES THAT HELD ON ASSUMED ZEROS, each with the lines taken as nil. A pass has no
        # card, so this is where a reviewer reads which lines a passed relation never saw.
        "assumed_zero_passes": _assumed_zero_passes(rows, template_def, locale),
        # Unenforceable first — it is the only one invisible in every count — then the rest in the
        # report's own order. UNVALIDATED alarms are included and the statement rows also carry
        # the status, so the client renders alarms from THIS list only and never synthesises one
        # from a status, or the same alarm appears twice.
        "alarms": [alarm(a) for a in unenforceable]
                  + [alarm(a) for a in report.alarms if a.get("code") != ALARM_UNENFORCEABLE],
        # `{page, folio, reason, sections}` per page the reader meant to read and did not
        # (services/unread_pages.py). Empty for a run that read every page, and for a run stored
        # before the record existed.
        "unread_pages": unread,
        # `failed_reported_elsewhere` is deliberately absent here rather than seeded with a zero:
        # this frame cannot derive it, and a placeholder integer that a later frame is supposed to
        # overwrite is precisely the fabricated count this codebase keeps deleting. `_build_review`
        # sets it from the `covered` set that suppressed those relations.
    }


# How many assumed-zero lines a sentence names before it counts the rest. A section reconciliation
# can take fifty lines as nil; the full list travels beside the sentence (`assumed_zero`).
_ASSUMED_ZERO_NAMED = 6


def _assumed_zero_note(keys: list[str], labels: dict[str, str], locale: str) -> str:
    """"Assumed zero: …" — the lines a relation took as nil because the filing does not print
    them, named by their template labels; past `_ASSUMED_ZERO_NAMED`, counted ("… +44")."""
    names = ", ".join(labels.get(k, k) for k in keys[:_ASSUMED_ZERO_NAMED])
    more = len(keys) - _ASSUMED_ZERO_NAMED
    return f"{_t('Assumed zero', locale)}: {names}" + (f" … +{more}" if more > 0 else "")


def _assumed_zero_passes(rows: list[dict], template_def: dict | None, locale: str) -> list[dict]:
    """Every relation that PASSED with absent components taken as zero, in the stored order.

    ``details.assumed_zero`` has been recorded on every result since the nil rule was written and
    was shown nowhere, so a pass reached on three assumed zeros read exactly like a pass on a fully
    extracted section. Coverage counts these apart (``passed_assumed_zero``); this lists them.
    """
    from app.services.rollups import node_labels

    labels = node_labels(template_def, locale) if template_def else {}
    out: list[dict] = []
    for res in rows:
        d = res.get("details") or {}
        zeros = [str(k) for k in (d.get("assumed_zero") or [])]
        if res.get("status") != "pass" or not zeros:
            continue
        target = str(d.get("target") or "")
        out.append({"rule_id": res.get("rule_id"), "statement": d.get("statement"),
                    "scope": res.get("scope_key"), "target": target,
                    "target_label": labels.get(target, target),
                    "assumed_zero": [{"key": k, "label": labels.get(k, k)} for k in zeros],
                    "note": _assumed_zero_note(zeros, labels, locale)})
    return out


# Evidence key → the label the accepted figure is shown under, per subject kind. The keys are the
# ones each builder in this module emits; the labels are the ones its `calc` already uses, so an
# accepted card reads like the card that was accepted.
_EVIDENCE_LABELS: dict[str, dict[str, str]] = {
    "balance": {"assets": "Total assets", "eqliab": "Total equity and liabilities",
                "diff": "Difference", "derived": "Totals derived from the section subtotals"},
    "equity_tie": {"closing_label": "Closing balance row", "closing": "Closing balance",
                   "bs_equity": "Total equity per the balance sheet", "diff": "Difference"},
    # One card per (note, basis, period) covering every untied face line on that note, so the
    # figures are per-face and `entries` is a nested map printing each face line under its own key.
    "structural": {"actual": "Reported", "expected": "Sum of template components",
                   "diff": "Difference", "sign_suspect": "Sign suspect",
                   "components": "Components", "inputs_now": "Figures now on the lines it uses"},
    # A guard asserts a condition, not an equality: its figures ARE its violation set (`violations`
    # is a nested map, so its members print under their own canonical keys).
    "guard": {"violation_count": "Violations", "violations_keys": "Lines in violation",
              "violations": "Violations", "inputs_now": "Figures now on the lines it uses"},
    "calculated_mismatch": {"reported": "Printed", "computed": "Computed",
                            "diff": "Difference", "components": "Components"},
    # The one row-shaped card. The concept it mapped to — when it mapped to one the template does not
    # declare — lives in the SUBJECT rather than here: what a reviewer accepts is that the caption
    # really is that concept, so a re-run that files the row elsewhere is a different claim, not the
    # same one re-confirmed. What travels here is the FIGURE, which is what the card prints.
    #
    # `uncomputed`, `off_template` and `low_confidence` had entries here and no longer do, with their
    # cards. `off_template`'s findings are raised as `unmapped` (one category, two ways in); the other
    # two are not raised at all. An accepted judgement stored against one of them is served as
    # ORPHANED rather than silently dropped — see `_serve_judgements`.
    "unmapped": {"value": "Value"},
    # A swept card's figures ARE its rows, keyed "caption · page": the nested map prints each one.
    "swept": {"rows": "Rows swept here"},
    "readings_disagree": {"model": "The model's figure, on the line",
                          "note": "The configured note reading"},
}


def _evidence_label(subject: dict, key: str, locale: str) -> str:
    """The localized label for one evidence key, falling back to the key itself.

    A component's key IS its label here: ``components`` is keyed on canonical_key precisely so a
    locale cannot change an identity, and printing the raw key beats printing nothing.
    """
    return _t(_EVIDENCE_LABELS.get(str(subject.get("k") or ""), {}).get(key, key), locale)


def _evidence_value(v, locale: str) -> str:
    """One accepted figure, formatted HERE. The client formats no number — same reason the card's
    `calc` and the flip action's displays are server-formatted."""
    if v is None:
        return "—"
    if isinstance(v, bool):
        return _t("Yes" if v else "No", locale)
    if isinstance(v, (int, float)):
        return f"{v:,.0f}"
    return str(v)


def _unmapped_value_shown(val) -> str:
    """An unmapped card's figure as the card prints it: thousands separated, every printed decimal
    kept (``_shown``), and a value that is not a figure at all printed as it was read.

    ONE spelling for the card and for the figures served under an acceptance of it, so the two
    cannot disagree about how the same figure looks. The card's evidence keeps the unformatted
    string — see the unmapped builder for why it must.
    """
    if val is None:
        return "—"
    amount = _amount(val)
    return str(val) if amount is None or not amount.is_finite() else _shown(amount)


def _evidence_rows(subject: dict, evidence: dict, locale: str) -> list[list[str]]:
    """The judged figures as ``[label, value]`` pairs — the same two-column shape as a check's
    ``calc``, so the client reuses one renderer for both."""
    out: list[list[str]] = []
    for key, val in (evidence or {}).items():
        if subject.get("k") == "unmapped" and key == "value":
            # Stored unformatted (it is what the acceptance was digested over), printed the way the
            # card prints it, so "as accepted" and "now" read alike when they are alike.
            out.append([_evidence_label(subject, key, locale), _unmapped_value_shown(val)])
            continue
        if isinstance(val, dict):
            # A nested map is the component list; each component is its own row.
            out += [[_evidence_label(subject, k, locale), _evidence_value(v, locale)]
                    for k, v in val.items()]
            continue
        out.append([_evidence_label(subject, key, locale), _evidence_value(val, locale)])
    return out


def _subject_label(subject: dict, locale: str) -> str:
    """A judged finding named in prose, for a judgement whose finding is no longer raised.

    An orphaned row is never auto-deleted, so the screen has to be able to say what it was about
    without the check that produced it.
    """
    def L(s: str) -> str:
        return _t(s, locale)

    kind = str(subject.get("k") or "")
    if kind == "balance":
        return L("Balance sheet identity")
    if kind == "equity_tie":
        return L("Equity statement closing balance")
    if kind == "note_tie":
        # No longer produced — note-tie cards are not raised (see the review-queue builder). Kept
        # because a JUDGEMENT recorded against one before that change is still in the store, and a
        # stored judgement whose subject cannot be labelled renders as a blank row.
        return f"{L('Note')} {subject.get('note') or ''}".strip()
    if kind == "structural":
        return f"{L('Template relation')} {subject.get('rule_id') or ''} · " \
               f"{subject.get('scope') or ''}"
    if kind == "guard":
        # Named by the SENTENCE, not only the id: the id is what could not tell two guards apart,
        # and an orphaned row has no card left to read the sentence off.
        return f"{L('Rulebook guard')} {subject.get('rule_id') or ''} · " \
               f"{subject.get('scope') or ''} · {subject.get('rule') or ''}".strip()
    if kind == "calculated_mismatch":
        return f"{L('Printed subtotal')} · {subject.get('key') or ''}"
    if kind == "uncomputed":
        return f"{L('Unverified subtotal')} · {subject.get('key') or ''}"
    if kind == "unmapped":
        return f"{L('Unmapped line')} · {subject.get('label') or ''}"
    if kind == "swept":
        return f"{L('Rows swept into an Others line')} · {subject.get('key') or ''}"
    if kind == "readings_disagree":
        return f"{L('Two readings disagree')} · {subject.get('key') or ''} · " \
               f"{subject.get('basis') or ''}/{subject.get('period') or ''}"
    if kind == "model_replaced_printed":
        return f"{L('The model replaced a printed figure')} · {subject.get('key') or ''}"
    if kind == "off_template":
        # Both halves, because either alone leaves the orphaned row unreadable: the caption says
        # which printed line, and the key says which concept the template would not carry.
        return f"{L('Line mapped off the template')} · {subject.get('label') or ''} → " \
               f"{subject.get('key') or ''}"
    if kind == "low_confidence":
        return f"{L('Low-confidence mapping')} · {subject.get('label') or ''}"
    return L("A finding that is no longer raised")


def _changed_label(subject: dict, keys: list[str], locale: str) -> str:
    """The quantities that moved since the acceptance, named. "Something changed" over a card of
    figures leaves the reader to diff by eye."""
    return ", ".join(_evidence_label(subject, k, locale) for k in keys)


def _conflict_note(subject: dict, count: int, withheld: bool, locale: str) -> str:
    """What the screen must say when the queue cannot tell two findings apart.

    Said outright, in the reviewer's own words, because the alternative shipped once: the queue
    attributed one reviewer's verdict to a finding they never saw and captioned both cards
    "accepting one accepts them all", which was false of figures that differed. There is no
    honest acceptance available here, so the card says why and offers none.
    """
    def L(s: str) -> str:
        return _t(s, locale)

    cannot_tell = L("findings here share one identity but printed different figures, so the queue "
                    "cannot tell them apart. None of them can be accepted until the extraction "
                    "distinguishes them.")
    note = f"{count} {cannot_tell}"
    if withheld:
        note = note + " " + L("A recorded acceptance for this identity is being withheld: it "
                              "cannot be matched to one of these findings, and attributing it to "
                              "the wrong one would put a name against figures nobody examined.")
    return note


# A PRINTED TOTAL IS NOT A FIGURE TO PLACE. Its figure is the sum of rows the output carries, and
# the card's remap cannot take it anywhere either — a calculated line is not a remap target — so a
# card for it is a finding a reviewer can do nothing with. The residual stage records why it would
# not sweep a row into its section's Others (`stages.residual`), and these three reasons say the row
# IS a total: the reader gave it a subtotal's or a statement total's role, or its caption reads as
# one.
_PRINTED_TOTAL_FLAGS = ("residual_ineligible:section subtotal",
                        "residual_ineligible:statement total",
                        "residual_ineligible:total caption(")


def _printed_total(r: dict) -> bool:
    """Whether a row IS a printed total: by the residual stage's reasons above, or — on a statement
    whose residuals do not test captions, or a row no residual was asked about — by the same caption
    test (`stages.residual._reads_as_total`, each half of a bilingual caption on its own).

    An Others bucket's `exclude_hints` veto (`residual_never_sweep:exclude_hints:`) is NOT read as
    one, although most of the totals carry it: the hints also name COMPONENTS — 所得税费用,
    少数股东损益, "investment property", 收到其他与经营活动有关的现金 — and a component nothing placed
    is exactly what the card is for."""
    from app.stages.residual import _reads_as_total

    if any(str(f).startswith(_PRINTED_TOTAL_FLAGS) for f in (r.get("flags") or ())):
        return True
    return _reads_as_total(str(r.get("source_label") or "")) is not None


def _decomposed_parent(r: dict) -> bool:
    """A face figure the mapper split into its note's components and un-filed
    (`map_ontology`, flagged `decomposed_into:`): its money reaches the output through them, as a
    demoted gross parent's does through its children. Read the way `_demoted_parent` reads its own
    flag — on a row with NO key: a split the face-mapping contract could not verify is given an
    engine key instead (`face_mapping_contract._resolved_as_evidence`), and keeps its card."""
    return (not r.get("canonical_key")
            and any(str(f).startswith("decomposed_into:") for f in (r.get("flags") or ())))


def _placed_on_a_part(key: str | None) -> bool:
    """Whether a row was placed on a PART — a `sub__` line item, which the template prints no
    column for by design and adds into its parent's cascade (CLAUDE.md, "the template boundary").
    The configuration recognised the row; that the part has no column is not a mapping failure."""
    return bool(key) and str(key).startswith("sub__")


def _raises_unmapped_card(i: int, r: dict, declared_keys: set[str], on_a_matrix: set[int],
                          templated: bool) -> bool:
    """Whether row ``i`` raises the row-shaped ``unmapped`` card — ONE spelling of it.

    Read by the queue and by the gap explanation, so the explanation can only ever name a row that
    has a card to map it from, and the two cannot drift apart. A row reaches no line of the output
    when nothing claimed its caption, when it was claimed for a concept the template declares
    nowhere, or when it carries an engine key; and it is exempt when it is a demoted gross parent, a
    matrix row, or a row printed in the notes — see ``_build_review`` for why each one is.

    AND WHEN A PERSON COULD DO NOTHING WITH THE CARD, which was most of the queue on the reference
    filings: a row placed on an internal PART (`_placed_on_a_part`, 11–34 a filing — its figure
    reaches its parent's cascade), a face figure the mapper split into its note's components
    (`_decomposed_parent`, filed under those concepts, as a demoted parent's are), and a PRINTED
    TOTAL (`_printed_total`). Each of those reaches the output already, or is the sum of rows that
    do, and mapping one by hand would count its figure twice.
    """
    from app.stages.face_mapping_contract import is_unclassified_face_key

    key = r.get("canonical_key")
    if _placed_on_a_part(key):
        return False
    off_template = bool(key and templated and key not in declared_keys and i not in on_a_matrix)
    if key and not off_template and not is_unclassified_face_key(key):
        return False
    if _demoted_parent(r) is not None:
        return False
    if _decomposed_parent(r):
        return False
    if _printed_total(r):
        return False
    if any(v.get("column_index") is not None for v in (r.get("values") or [])):
        return False
    return str(r.get("printed_in") or "").lower() != "notes"


def _unmapped_card_positions(rows: list[dict], template_def: dict | None) -> list[int]:
    """The positions of the rows that raise an ``unmapped`` card, in row order."""
    declared_keys = _declared_line_keys(template_def)
    on_a_matrix = _rows_on_a_matrix_face(rows, template_def)
    templated = template_def is not None
    return [i for i, r in enumerate(rows)
            if _raises_unmapped_card(i, r, declared_keys, on_a_matrix, templated)]


def _build_review(rows: list[dict], filename: str, locale: str = "en",
                  reconciliation: list[dict] | None = None,
                  structural: list[dict] | None = None,
                  template_def: dict | None = None,
                  judgements: list[dict] | None = None,
                  run_id: str = "",
                  coverage_block: dict | None = None,
                  cross_check: "_CrossCheck | None" = None,
                  line_item_set=None,
                  pages: list[dict] | None = None,
                  explain: bool = False,
                  notes: list[dict] | None = None,
                  structural_live: bool = False) -> dict:
    """Derive the human-in-the-loop review queue from a real extraction — the QA the analyst works
    before export. No demo data involved.

    THREE THINGS REACH THIS QUEUE, and two more beside them: rows swept into an Others line, and two
    readings of one figure that disagree (``_swept_checks``, ``_conflict_checks``; ``notes`` is the
    run's note detail, read to say where the note reading's figure was printed). The three:

    1. a figure extracted from the face of a statement that reaches NO LINE of the output — either
       nothing claimed the caption, or something claimed it for a concept the run's own template puts
       on no statement. One card kind (``unmapped``), two ways in, because from the output's point of
       view they are the same fact: the grid renders the template's lines and nothing else, so such a
       figure appears nowhere at all unless this queue reports it. It ends at a ``remap`` control,
       which is what makes the report an action rather than a complaint.
    2. a VALIDATION RULE that fails — the balance identity, the equity tie, the rulebook's relations
       and its cross-concept guards.
    3. a SECTION SUBTOTAL that does not match the extracted values — a printed subtotal its own
       components do not come to (``calculated_mismatch``), or a rollup relation that breaks.

    WHAT DELIBERATELY DOES NOT REACH IT, though each was a card once: a weakly-mapped line (a
    mapping's strength is a property of the mapping, shown on the row's own confidence badge, and the
    right answer to a weak match is to match it better rather than to bill an analyst for it — it is
    still COUNTED, see ``weak_mappings``), and a calculated line with no extracted components (a
    coverage fact, reported in the coverage band and in the line's own inspector note, where an
    un-checkable relation belongs). Neither is one of the three, and both competed for attention
    with findings that are.

    ``judgements`` are the in-force ACCEPTED judgement rows for this document; each check comes
    back carrying its ``status`` (open / accepted / stale) so the queue distinguishes "nobody has
    looked at this" from "a named person examined these figures and recorded that they stand".

    What travels in the fingerprint, and what deliberately does NOT:

    * ``mapping_confidence`` and ``mapping_method`` travel in NO card's evidence, because no card is
      about a mapping's strength any more. They were quantized into the low-confidence card's
      fingerprint for a reason that was sound at the time — a collapse from 0.41 'fuzzy' to 0.02
      'llm' was otherwise served 'accepted' with nothing changed — and the mechanism went with the
      card. The lesson did not: it is why ``_prov_anchor`` and ``judgement.q`` bucket rather than
      omit.
    * every localized string — title, where, severity, fix, calc labels — because one judgement
      has to hold in all four locales.
    * the formatted ``delta``, the row index and the check id.
    * the human-facing source LABEL ("p.1"). The subject carries ``_prov_anchor`` instead — the
      precise, content-derived locator — because the page label is shared by every line on the
      page, and two findings sharing an identity is how an acceptance on one came to be reported
      as a named judgement on another. That anchor is the row LABEL's geometry, never the value's:
      a subject that moved with the figure reported a still-open finding as corrected. Label-box
      jitter across the anchor's grid re-opens a finding, which is the failure direction worth
      accepting; see ``_ANCHOR_GRID``.
    * ``details.tolerance``, because it is not displayed on the card. Fingerprinting an invisible
      field would withdraw an acceptance for a reason the human was never shown. ``assumed_zero``
      IS displayed now ("Assumed zero: …") and is fingerprinted where a card has any.
    * ``explained_by`` — the printed row that accounts for a calculated or structural card's
      difference, and the ``remap.explains`` list on that row's own card. Both are recomputed on
      every read (``services/gap_explanation.py``), and an acceptance made before an explanation
      appeared must not go stale because of it.

    ``explain`` turns those on. GET /review asks for them; the accept route and the commentary
    render no card, so they do not pay for the evaluation. ``line_item_set`` gives the explanation
    its section vocabulary and ``pages`` the classifier's statement for each page.

    ``structural_live`` says ``structural`` was evaluated from these rows as they now stand
    (``_structural_for_run``) rather than read off the run as stored; see ``_structural_checks``.
    """
    from app.services import judgement

    def L(s: str) -> str:
        return _t(s, locale)

    _UNMAPPED_FIX = ("No canonical concept matched with confidence. Pick the correct template "
                     "line item, or add an alias so future runs map it automatically.")
    _LOWCONF_FIX = ("The mapping is uncertain. Confirm the concept is correct or reassign it; "
                    "the value and its source location are shown so you can verify against the document.")
    _OFFTPL_FIX = ("This figure was mapped to a concept the run's template does not put on any "
                   "statement, so it appears on no spread. Re-map it to a template line item, or "
                   "un-map it to record that it belongs on none — or re-extract against the "
                   "current template, which may already declare it.")
    stats: dict = {}
    accounting = _accounting_checks(rows, reconciliation or [], locale, structural or [],
                                    template_def, stats=stats, cross_check=cross_check,
                                    structural_live=structural_live)
    checks: list[dict] = list(accounting)
    remap_targets = _remap_targets(template_def, locale)
    # THE LINES A SUGGESTION MAY NAME: the ones this card's remap control offers, whether or not the
    # gap explanations below are asked for (`_suggested`).
    offerable = {t["canonical_key"]: t for t in remap_targets}
    # WHICH PRINTED ROW EXPLAINS A DIFFERENCE, per basis the document presented. Un-netted, like
    # `_calculated_checks`, so the explanation describes the arithmetic the card states.
    explanations: dict[str, dict] = {}
    targets_by_key: dict[str, dict] = {}
    if explain and template_def is not None:
        targets_by_key = {t["canonical_key"]: t for t in remap_targets}
        explanations = {
            b: _gap_explanations(rows, template_def, b, cross_check=cross_check or _CrossCheck(),
                                 line_item_set=line_item_set, pages=pages, locale=locale)
            for b in ("consolidated", "standalone") if any(_basis_values(r, b) for r in rows)}
        _attach_explanations(checks, explanations, rows, template_def, locale, targets_by_key)
    # The extracted lines the accounting findings NAME, each contributed by the builder that knows
    # which lines its card indicts. The header's third tile counts the rows in none of them.
    named = {k for c in accounting for k in (c.get("names") or []) if k}
    unmapped = 0
    # WEAK MAPPINGS ARE COUNTED BUT NOT QUEUED. The queue carries three things — a face figure
    # nobody could place, a failed validation rule, a section subtotal that does not match its
    # components — and a mapping the engine made at low confidence is none of them: the figure IS
    # published, and the row carries its own score for the Workspace badge to colour.
    #
    # Counted anyway, because two surfaces would otherwise report that the data got better when all
    # that happened is that this queue stopped asking: the credit commentary's "figures are
    # provisional pending sign-off" caveat keys off outstanding review work, and the "lines carrying
    # no finding" tile would absorb every weakly-mapped line and certify it clean. Neither is a
    # queue, and neither is entitled to the improvement.
    weak_mappings: set[int] = set()
    # WHETHER THIS RUN HAS A TEMPLATE AT ALL is `template_def is None` and nothing else — the same
    # spelling `_build_statement` gates its no-template fallback on, so the grid and the queue cannot
    # disagree about it. It is deliberately not "are there any declared keys": a pinned definition
    # with an empty `statements` list is valid (the schema defaults it, and the publish gate does not
    # demand one), and reading emptiness as "no template" made the grid refuse every statement while
    # the queue raised nothing — every extracted figure then appearing nowhere and named by nothing,
    # under a refusal promising they were in the review queue.
    templated = template_def is not None
    declared_keys = _declared_line_keys(template_def)
    on_a_matrix = _rows_on_a_matrix_face(rows, template_def)
    # Row POSITIONS with a finding against them, not keys: an unmapped row has no canonical key,
    # and two rows can legitimately print the same caption, so matching those by label would credit
    # one row's finding to another.
    indicted: set[int] = set()
    # A MATRIX ROW IS NOT A MAPPING FAILURE, and on a real filing it is most of them. The statement
    # of changes in equity is a grid — movement rows against reserve columns ("At 1 January 2023",
    # "Transfer to statutory surplus reserve", "Dividends paid to non-controlling shareholders") —
    # and the template has no concept for a movement, because the statement is served through the
    # matrix view instead (``documents._matrix_columns``). Those rows were never candidates for a
    # canonical key, so reporting them as "extracted but unmapped" indicts the reader for not doing
    # something nothing asked it to do.
    #
    # Measured on the China SCE 2023 filing: 32 of 44 unmapped rows are that one statement, and it
    # has no mapped rows at all. Left in, the queue's largest category is noise, and the one thing
    # the category is FOR — a face figure nobody could place — is buried under it.
    #
    # ``column_index`` is the positive signal, not the page's statement: it is set in exactly one
    # place (``row_reconstruct`` matrix path, where it holds the printed left-to-right position of a
    # component column) so a row carrying it came off a matrix, and a row that does not is judged as
    # before whatever page it sits on.
    for i, r in enumerate(rows):
        if (r.get("canonical_key") or "") in named or (r.get("source_label") or "") in named:
            indicted.add(i)
        key = r.get("canonical_key")
        from app.stages.face_mapping_contract import is_unclassified_face_key
        engine_unclassified = is_unclassified_face_key(key)
        conf = r.get("mapping_confidence")
        flags = r.get("flags") or []
        first = (r.get("values") or [{}])[0]
        val = first.get("value")
        where = f"{filename} · {_prov_label(first.get('provenance'))}"
        # Whether the MAPPING is weak, spelled once. It raises no card — see `weak_mappings` — but
        # it is counted, because two other surfaces must not report better data because this queue
        # stopped asking.
        weak = ("low_mapping_confidence" in flags
                or (isinstance(conf, (int, float)) and conf < _low_conf_threshold()))
        if key and weak and not engine_unclassified:
            weak_mappings.add(i)
        # REACHES NO LINE IN THE OUTPUT — one category, two ways in. Either nothing claimed the
        # caption, or something claimed it for a concept THIS TEMPLATE DOES NOT DECLARE, and from the
        # output's point of view those are the same fact: an extracted face figure that appears on no
        # line of the spread. The second used to be its own kind (`off_template`); deleting it
        # outright would have been worse than keeping it, because such a row reaches no grid either,
        # so with no card it reaches nothing at all and disappears in silence. It is reported here
        # instead — the queue keeps its three categories and no figure is lost.
        #
        # A row the MATRIX shows is exempt: the equity statement is served as a grid, so its
        # movements do reach the output even though no template LINE declares them.
        off_template = bool(key and templated and key not in declared_keys
                            and i not in on_a_matrix)

        # THE EXEMPTIONS, decided by `_raises_unmapped_card` — the one spelling the gap explanation
        # reads too, so it can only name a row that has a card here:
        #
        # * A DEMOTED GROSS PARENT IS NOT A MAPPING FAILURE. It mapped — often exactly — and was
        #   then un-filed on purpose, because its components are on the face too and filing both
        #   would count the money twice (`map_line_items._enforce_containment`). Its money IS on the
        #   face, through those components. Reporting it here told the reader "nothing recognised
        #   this caption" about a caption recognised at 1.0, and on the real filing it was 5 of the
        #   12 cards in this category. Where the components do NOT add up to it, that IS a finding
        #   and `_containment_checks` raises it as what it is: a printed total the lines that
        #   replaced it do not account for.
        # * ON THE FACE OF THE STATEMENTS, which is the whole of this category. Two positive
        #   signals exclude a row, and both are POSITIVE on purpose — a row the extraction could
        #   not place anywhere is judged as before, so an unstamped row cannot fall out of the
        #   queue for want of a stamp:
        #
        #   - `column_index` says the row came off a MATRIX. It is set in exactly one place
        #     (``row_reconstruct``'s matrix path, where it holds the printed left-to-right
        #     position of a component column), so a row carrying it is an equity-statement
        #     movement served through the matrix view rather than a template line. Those rows were
        #     never candidates for a canonical key. Measured on the China SCE 2023 filing: 32 of
        #     44 unmapped rows were that one statement, and it has no mapped rows at all — left
        #     in, the queue's largest category is noise and the one thing it is FOR is buried.
        #   - `printed_in is NOTES` says the row was printed in the NOTES rather than on a face
        #     statement. A note's detail lines are served through the Notes tab and the note-detail
        #     routes; they are not lines of the spread and were never going to be, so an unplaced
        #     one is not the defect this category names. (On the real filing every unplaced row is
        #     already a face row, so this changes no count today — it is here so a filing whose
        #     notes carry unplaceable captions cannot fill the queue with them.)
        if _raises_unmapped_card(i, r, declared_keys, on_a_matrix, templated):
            unmapped += 1
            indicted.add(i)
            checks.append({
                "id": f"chk-unmapped-{i}", "type": "unmapped", "icon": "?",
                "title": r.get("source_label", "Line item"), "where": where,
                # `med`, not `high`: this is a figure to PLACE, not an arithmetic failure. It
                # used to say `low`, which the screen painted red — the loudest colour on the queue
                # went to its mildest finding while every failed check rendered informational-indigo.
                # See `toneColors` in Review.tsx for the vocabulary all three now share.
                "severity": L("Unmapped"), "tone": "med", "delta": "—",
                "target": r.get("source_label", ""),
                # Localized like every other card's labels: "Value" already had a translation that
                # this expression never asked for, which is a translation that does not reach the
                # screen it was written for.
                "calc": [
                    [L("Source label"), r.get("source_label", ""), False],
                    # WHICH OF THE TWO REASONS IT IS. A row that mapped to a concept this template
                    # does not declare has a concept to name, and naming it is the difference
                    # between "nothing recognised this caption" and "the rulebook and the template
                    # disagree about this line" — different fixes, same category.
                    [L("Mapped to"),
                     key if off_template and not engine_unclassified
                     else L("— (no confident match)"), True],
                    # Formatted like every other card's figure (thousands separated), but with
                    # every printed decimal kept: this is one figure as read, not an arithmetic
                    # result, so rounding it would hide a digit the evidence below still holds.
                    [L("Value"), _unmapped_value_shown(val), False],
                ],
                "fix": L(_UNMAPPED_FIX),
                # The row INDEX in this id is a render key only — the React list key and the
                # store's openCheck expand key. Judgement identity is `subject_key`, never `id`,
                # because a row index moves whenever extraction composition changes and an
                # acceptance that followed it would land on a different line item and hide a real
                # problem. Do not rename the id: the client keys its expanded state on it.
                #
                # `anchor` is `_prov_anchor`, NOT the "p.1" the card prints: a page label makes
                # every unmapped line on a page one identity, and accepting one of two "Others"
                # lines then fabricated a judgement on the other.
                # THE CONCEPT IS PART OF THE IDENTITY WHEN THERE IS ONE. For a row that mapped to
                # something the template does not declare, what a reviewer accepts is "this caption
                # really is that concept, and the template is what needs fixing" — so a re-run that
                # files the row elsewhere is a DIFFERENT claim, not the same one re-confirmed. A row
                # nothing claimed has no concept to put here, and its identity is the caption and
                # its geometry alone.
                "subject": {"k": "unmapped", "label": judgement.norm(r.get("source_label")),
                            "anchor": _prov_anchor(first.get("provenance")),
                            **({"key": key} if off_template and not engine_unclassified else {})},
                # The figure AS READ, unformatted, and it must stay that way: this string is what
                # every recorded acceptance of an unmapped card was digested over, so formatting it
                # here would reopen each of them as stale over a figure that did not move. The card
                # prints `_unmapped_value_shown(val)` — the same figure, thousands separated, no
                # digit dropped — so string equality on this still invents no rounding the screen
                # never applied.
                "evidence": {"value": str(val) if val is not None else None},
                # …and the fix the sentence above promises. `_UNMAPPED_FIX` has always said "Pick the
                # correct template line item"; until this there was nothing on the card that could.
                # It names the calculated lines mapping this row would close, when it explains any.
                "remap": _remap_offer(r, locale, explains=_explains_for_row(
                    i, explanations, template_def, locale, targets_by_key),
                    targets_by_key=offerable),
            })
    # The rows swept into each Others line, and the figures two readings disagree on. Each card
    # carries the line it is about (`line`), which is where "Open in workspace" lands.
    swept = _swept_checks(rows, template_def, locale)
    conflicts = _conflict_checks(rows, template_def, locale, notes=notes, pages=pages)
    checks += swept + conflicts
    for c in checks:
        c["subject_key"] = judgement.subject_key(c["subject"])
        c["evidence_digest"] = judgement.evidence_digest(c["evidence"])
        # Only the structural builder can offer a mechanical fix, and only it can have edited
        # inputs behind an un-recomputed relation. Every other card is explicit about having
        # neither rather than leaving the key absent for the client to guess at.
        c.setdefault("fix_action", None)
        # `names` — the extracted lines a card indicts — is EMPTY on the row-shaped findings rather
        # than absent: an unmapped card is about the row it was built from and nothing else, and
        # naming that row by its caption would match a second row printed under the same caption.
        # The header's tile counts those by row POSITION instead (see `indicted`).
        c.setdefault("names", [])
        c.setdefault("inputs_edited", False)
        c.setdefault("inputs_edited_keys", [])
        c.setdefault("inputs_edited_note", "")
        # Only the three ROW-shaped findings are about a single printed line, so only they can be
        # re-mapped. An accounting finding is about a relation between several concepts; offering to
        # re-map it would have to guess which of them the analyst meant.
        c.setdefault("remap", None)
        # Explicit on every card, like the keys above: null unless a printed row explains the
        # difference this card reports (see `_attach_explanations`).
        c.setdefault("explained_by", None)
        c.setdefault("line", None)
        c.setdefault("swept_rows", [])
        c.setdefault("assumed_zero", [])
        c.setdefault("assumed_zero_note", "")
    applied = judgement.apply_judgements(
        checks, judgements or [],
        label_fn=lambda subj: _subject_label(subj, locale),
        rows_fn=lambda subj, ev: _evidence_rows(subj, ev, locale),
        changed_fn=lambda subj, keys: _changed_label(subj, keys, locale),
        conflict_fn=lambda subj, n, withheld: _conflict_note(subj, n, withheld, locale))
    # Conflict first, then stale, then open, then accepted, stably so builder order survives
    # inside a rank. The client does no sorting: two orderings of one list is two answers to one
    # question.
    checks.sort(key=lambda c: judgement.rank(c["status"]))

    counts = applied["counts"]
    cov_block = coverage_block if coverage_block is not None \
        else _coverage_unavailable("not_extracted", locale)
    if cov_block.get("available"):
        # Derived by `_accounting_checks` from the very `covered` set that suppressed those
        # relations, and injected here because this is the only frame that has both. Computing it
        # a second time inside the coverage presenter is how the band starts contradicting the
        # cards above it.
        cov_block["failed_reported_elsewhere"] = stats.get("failed_reported_elsewhere", 0)
    total = len(checks)
    # ROWS NAMED BY NO FINDING — which is what the header tile beside it says, in all four locales.
    # It used to be `len(rows) - (unmapped + low_conf)`, so every line indicted by a balance, note
    # tie, structural, guard, calculated_mismatch or uncomputed finding was counted as having no
    # finding: a 9-row run with 4 checks against 4 of those rows rendered "4 open · 9 lines with no
    # finding". The old label ("passed") did not assert WHICH lines it counted; the new one does, so
    # the quantity is now the one the label names. `names` is contributed by each builder — see
    # `_accounting_checks`.
    #
    # THE POPULATION IS DEFINED ONCE, FOR BOTH PATHS, in services/review_lines.py — this route and
    # the sample route (api/routes/projects.py::_demo_review_summary) call the same predicate. Spelled
    # here as `len(rows) - len(indicted)`, it counted every serialized row including subtotals and
    # totals, while the sample counted only its `kind == "item"` rows: two populations under one
    # label, and the sample understated its own by the 8 subtotal/total rows no finding named.
    # A WEAKLY-MAPPED LINE IS NOT A CLEAN LINE, even though it no longer raises a card. Without
    # this the tile would grow by every retired low-confidence finding — on the filing this was
    # measured against, 56 lines moving from red to green because the queue stopped asking about
    # them — and a green counter beside a red one is exactly where a reader looks for "how much of
    # this is settled".
    passed = review_lines.lines_with_no_finding(
        rows, lambda i, _r: i in indicted or i in weak_mappings)
    # Each tab carries the check TYPES it selects, so the client filters by what the tab means
    # rather than by its position in this list. `types: None` is the everything tab. Positional
    # agreement between a server list and a client array is the bug that made the page-scope
    # chips filter by the wrong kind, and it is not repeated here.
    #
    # The tabs count by TYPE over the FULL list regardless of status, and no `statuses` dimension
    # is added: a second predicate would have to be spelled once here for the counts and once in
    # the TSX for the rows, and that drift is the counts-disagree-with-content bug the last three
    # commits closed. An accepted finding therefore stays in its tab and stays on screen.
    _assert_known_kinds(checks)
    accounting_types = sorted({c["type"] for c in accounting})
    return {
        "run_id": run_id,
        "checks": checks,
        "tabs": [
            {"label": L("All"), "count": total, "types": None},
            {"label": L("Checks"), "count": len(accounting), "types": accounting_types},
            {"label": L("Unmapped"), "count": unmapped, "types": sorted(_ROW_SHAPED_TYPES)},
            # Served only when this run raised one, so no chip filters the list to nothing.
            *([{"label": L("Swept into Others"), "count": len(swept),
                "types": sorted(_SWEPT_TYPES)}] if swept else []),
            *([{"label": L("Readings disagree"), "count": len(conflicts),
                "types": sorted(_CONFLICT_TYPES)}] if conflicts else []),
            # TWO CHIPS, ONE PER SHAPE, and no chip for a kind that cannot be emitted. The tabs
            # partition the list, so a chip whose `types` select nothing renders as a permanent "0"
            # that filters the list to empty — a control that looks like a filter and is a dead end.
            # "Low confidence" and "Off template" went with their cards. The accounting chip carries
            # the types actually EMITTED on this run rather than all of `_ACCOUNTING_TYPES`, so
            # clicking it selects exactly the cards below it.
        ],
        # `open` is outstanding work, so it includes the stale cards — someone vouched for figures
        # that have since moved, which is more urgent than an untouched finding, not less — and the
        # conflict cards, which nobody can accept at all. `stale` and `conflict` are those subsets,
        # reported separately so the screen can say each one out loud.
        # SERVED, not recomputed by each reader. A weak mapping raises no card, but two consumers
        # need to know how many there are — the commentary (so its data-quality caveat does not
        # lapse because this queue narrowed) and the header tile (so a weakly-mapped line is not
        # counted as carrying no finding). Both read it from here.
        "weak_mappings": len(weak_mappings),
        "summary": {"open": counts["open"] + counts["stale"] + counts["conflict"],
                    "accepted": counts["accepted"], "stale": counts["stale"],
                    "conflict": counts["conflict"], "passed": passed},
        "judgements": {"orphaned": applied["orphaned"]},
        "coverage": cov_block,
        # The template lines a row-shaped finding may be re-mapped onto. ONCE per payload, not per
        # card: 180-odd concepts repeated on every unmapped row is the same list served forty times.
        # Empty when the run named no template, which is also when the offer is refused — there is
        # nothing to map onto and a select with no options is worse than no control.
        "remap_targets": remap_targets,
    }


@router.get("/{document_id}/audit",
            dependencies=[Depends(require(Permission.COMMENTARY_VIEW)),
                          Depends(authorized_document)])
def get_document_audit(document_id: str) -> dict:
    """This document's audit trail — every run against it, with token usage and how long it took.

    THE GAP THIS CLOSES. Runs against an uploaded document have always been recorded, under the
    DOCUMENT's id: extraction (both outcomes) in ``extractions._run_extraction_task``, and the credit
    narrative in ``generate_credit_narrative`` below. Nothing served that key. The only audit route
    was ``/projects/{id}/audit`` and the client asked it for the demo project, so every real run
    wrote an entry into a bucket no screen could reach — an audit trail that existed and could not be
    read, which is indistinguishable from not keeping one.

    Same permission as the project trail (COMMENTARY_VIEW — the Analysis screen is where both are
    shown) and the same ownership predicate as every other read of a document, so one analyst cannot
    read another's runs and a document they may not see answers 404 rather than 403.

    No seeded rows are folded in, unlike the project route: those describe the sample, and mixing
    them into a real filing's trail would put runs that never happened under this document's name.
    """
    from app.services import audit as audit_svc

    return audit_svc.served_trail(document_id)


@router.get("/{document_id}/runs", dependencies=[Depends(authorized_document)])
def list_document_runs(document_id: str, session: Session = Depends(db)) -> dict:
    """Every extraction run against this document, newest first — light enough for a picker (no
    ``result``), so switching between historical runs on the Workspace does not download each
    one's full spread just to populate the list a reader chooses from.
    """
    from app.db.models import ExtractionRun

    rows = session.execute(
        select(ExtractionRun)
        .where(ExtractionRun.document_id == document_id)
        .order_by(ExtractionRun.created_at.desc())
    ).scalars().all()
    return {"runs": [{"run_id": r.id, "run_number": r.run_number, "status": r.status,
                      "created_at": r.created_at.isoformat(),
                      "rulebook": (r.options or {}).get("rulebook")}
                     for r in rows]}


@router.get("/{document_id}/run", dependencies=[Depends(authorized_document)])
def get_document_run(document_id: str, run_id: str | None = Query(None),
                     session: Session = Depends(db)) -> dict:
    """The latest extraction result for a document (drives the Export preview/counts for a
    real run), or one NAMED historical run when ``run_id`` is given. 404 until the document has
    been extracted, and 404 (not a silent fall-back to latest) for a ``run_id`` that does not
    belong to this document — the same "cannot say" the caller already handles for no run at all.
    """
    from app.db.models import Document

    if session.get(Document, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    run = _run_for_read(session, document_id, run_id)
    if run is None or not run.result:
        raise HTTPException(status_code=404, detail="No extraction run yet for this document")
    # Which rulebook this run read the filing against, as the run recorded it (see
    # ``routes.extractions.rulebook_record``). Reported, never re-derived: a reader deciding after
    # the fact which rulebook "must" have been in force is how a superseded one got labelled as
    # the current one.
    # WHICH STATEMENTS THIS SPREAD HAS, so the Workspace's tabs are the template's rather than a
    # hardcoded three. Read off the template the RUN was pinned to, never the newest one stored:
    # a template published later must not change the tabs above an existing spread, which is the
    # same rule ``_template_for_run`` exists to hold. A run with no template gets an empty list and
    # the client falls back — an empty list means "this run cannot say", not "this run has none".
    from app.services.statements import declared_statements

    # WHICH BASES THIS FILING ACTUALLY LABELLED, so the Workspace opens on one it has instead of
    # always opening on Consolidated and then substituting. A filing that printed one column has one
    # answer; offering a choice between two when only one exists invites the analyst to click the
    # empty one, and the substitution notice then explains a situation the screen created.
    #
    # Read off the run's own rows — the same reading ``basis_values`` filters by, so the selector and
    # the grid cannot disagree about which bases exist. Empty means nothing was extracted.
    from app.services.export_workbook import has_workbook

    template_def = _template_for_run(session, run)
    rows = _served_rows(run)
    return {"run_id": run.id, "status": run.status,
            "rulebook": (run.options or {}).get("rulebook"),
            "statements": declared_statements(template_def),
            "bases": bases_present(rows),
            # Whether the run's template ships its own workbook to export into (ICON's Company v3
            # workbook): the Export screen offers that format only when it does.
            "workbook_export": has_workbook(template_def),
            # The rows as every other reader serves them (a formula line evaluated again).
            "result": {**run.result, "rows": rows}}


def _narrative_in_force(run, rows: list[dict], credit: dict | None = None,
                        template_def: dict | None = None) -> tuple[dict | None, bool]:
    """``(the cached credit narrative, whether one was withheld)``.

    The narrative is prose a model wrote about the credit view's figures, and it is served only
    while those figures stand. It is stored with their digest (``credit_figures_digest``); when the
    credit view built from the rows as they now stand gives another digest — an edit, a revert, a
    remap or a re-evaluated formula moved a ratio, a rating or the stance — it is withheld and the
    screen says so instead of describing figures that are no longer there.

    A narrative stored before it carried the digest cannot say what it was written from: it is
    served while no figure on the run has been typed over or re-mapped, and withheld after.

    ``credit`` is the credit view the caller already built (any locale: the digest reads no label);
    without it one is built from ``rows`` and ``template_def``.
    """
    from app.services.analysis_llm import credit_figures_digest
    from app.services.derived import build_credit_analysis

    narrative = (run.result or {}).get("credit_narrative")
    if not narrative or not narrative.get("text"):
        return None, False
    stored = narrative.get("figures_digest")
    if stored is None:
        changed = any(r.get("edited") or any(str(f).startswith("remapped_by_reviewer:")
                                             for f in r.get("flags") or ())
                      for r in rows)
        return (None, True) if changed else (narrative, False)
    if credit is None:
        credit = build_credit_analysis(rows, list(run.result.get("disclosures") or []),
                                       locale="en", template_def=template_def)
    if credit_figures_digest(credit) != stored:
        return None, True
    return narrative, False


@router.get("/{document_id}/analysis", dependencies=[Depends(authorized_document)])
def get_document_analysis(document_id: str, locale: str = Depends(output_locale),
                          run_id: str | None = Query(None),
                          session: Session = Depends(db)) -> dict:
    """Derived analysis for a document — ratios, plain-language notes and the disclosure scan.

    Of the LATEST extraction, or of one NAMED historical run when ``run_id`` is given. Empty (but
    valid) until the document has been extracted.

    WHY ``run_id`` HAD TO BE ADDED. This route was pinned to `_latest_run`, and it is what the
    Disclosures screen reads — the screen carrying the contingent-liability findings. So opening a
    past run from the audit trail moved the Workspace, the notes, the export and the top bar onto
    that run while this screen went on showing the newest one. Two screens side by side, describing
    different extractions, with nothing saying so: a reader comparing a contingent-liability
    disclosure against the balance sheet beside it would have been comparing two different runs.

    `_run_for_read` is the convention the sibling routes already use, including its refusal to fall
    back: a `run_id` that does not resolve is a 404 rather than the latest run, because silently
    answering with a different extraction than the one asked for is the failure this whole pin
    exists to prevent.
    """
    from app.services.derived import (
        build_credit_analysis, build_free_notes, compute_ratios, localize_disclosures)

    run = _run_for_read(session, document_id, run_id)
    if run is None or not run.result:
        return {"ratios": [], "disclosures": [], "notes": [],
                "credit": build_credit_analysis([], [], locale=locale)}
    rows = _served_rows(run)
    # The run's own template, so this screen's ratios, credit factors and notes are computed from
    # the figures the spread shows — including calculated lines the filing does not print. Passing
    # None here is what left the Analysis screen reading a different set of numbers from the KPI
    # view beside it (see rollups.figures_as_shown).
    template_def = _template_for_run(session, run)
    disclosures = _with_quantified_amounts(
        localize_disclosures(run.result.get("disclosures", []), locale), rows)
    credit = build_credit_analysis(rows, disclosures, locale=locale, template_def=template_def)
    # Fold in the cached LLM narrative (auto-generated at extraction when a provider is
    # configured, or produced on demand) so the Analysis screen shows it without a click — while
    # the figures it was written from are still the ones on screen.
    narrative, withdrawn = _narrative_in_force(run, rows, credit)
    if narrative:
        credit = {**credit, "narrative": narrative}
    elif withdrawn:
        credit = {**credit, "narrative_withdrawn": True}
    return {
        "ratios": compute_ratios(rows, locale=locale, template_def=template_def),
        "disclosures": disclosures,
        "notes": build_free_notes(rows, locale=locale, template_def=template_def),
        # Credit view combines the extracted ratios with the report's narrative disclosures.
        "credit": credit,
    }


@router.post("/{document_id}/credit-narrative",
             dependencies=[Depends(require(Permission.ANALYSIS_RUN)), Depends(authorized_document)])
def run_credit_narrative_endpoint(document_id: str, locale: str = Depends(output_locale),
                                  session: Session = Depends(db),
                                  principal: Principal = Depends(current_principal)) -> dict:
    """Generate an LLM credit narrative that rationalises the deterministic credit view.

    The numbers stay deterministic — the model is given the already-computed stance, rating
    factors and report signals and only writes grounded prose (see analysis_llm.CREDIT_SYSTEM).
    Requires a real LLM provider (config ``llm.provider``); returns 409 when none is configured
    so the caller can keep using the deterministic summary. The run is written to the audit log."""
    from datetime import datetime, timezone

    from app.config import get_settings
    from app.ports.registry import registry as reg
    from app.services import audit as audit_svc
    from app.services.analysis_llm import run_credit_narrative
    from app.services.derived import build_credit_analysis, localize_disclosures

    run = _latest_run(session, document_id)
    if run is None or not run.result:
        raise HTTPException(status_code=404, detail="No extraction run yet for this document")

    rows = _served_rows(run)
    disclosures = localize_disclosures(run.result.get("disclosures", []), locale)
    credit = build_credit_analysis(rows, disclosures, locale=locale,
                                   template_def=_template_for_run(session, run))
    if not credit.get("factors") and not credit.get("flags"):
        raise HTTPException(status_code=422,
                            detail="Insufficient extracted data for a credit narrative")

    settings = get_settings()
    provider_id = settings.llm.provider
    entity = run.result.get("entity") or run.result.get("filename") or ""
    run_id = audit_svc.make_run_id(entity or "credit")
    if provider_id == "stub":
        raise HTTPException(
            status_code=409,
            detail="No LLM provider configured. Set llm.provider (e.g. 'anthropic') to enable "
                   "the credit narrative; the deterministic credit summary remains available.")

    try:
        provider = reg.get("llm", provider_id)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Timed around the provider call itself — the only part that takes any time, and the part a
    # reader comparing a slow narrative to a fast one is asking about. Started before the try so the
    # failure path measures the same interval as the success path.
    began = datetime.now(timezone.utc)
    try:
        result, meta = run_credit_narrative(provider, credit, entity=entity, locale=locale,
                                            max_tokens=settings.llm.max_tokens)
    except Exception as exc:  # provider unreachable / no key / bad response
        audit_svc.record(document_id, audit_svc.AuditEntry(
            run_id=run_id, entity=entity, action="credit_narrative", provider=provider_id,
            model=settings.llm.model, input_tokens=None, output_tokens=None, status="failed",
            duration_ms=audit_svc.elapsed_ms(began), actor=principal.username))
        raise HTTPException(status_code=502, detail=f"Credit narrative failed: {exc}") from exc

    model = meta.get("model", settings.llm.model)
    audit_svc.record(document_id, audit_svc.AuditEntry(
        run_id=run_id, entity=entity, action="credit_narrative", provider=provider_id,
        model=model, input_tokens=meta.get("input_tokens"),
        output_tokens=meta.get("output_tokens"), status="succeeded",
        duration_ms=audit_svc.elapsed_ms(began), actor=principal.username))

    # Persist the narrative on the run so the Excel/JSON export can fold it in, with the digest of
    # the figures it was written from: once they change, it is withheld (`_narrative_in_force`).
    # Reassigning the JSON column marks it dirty for the commit.
    from app.services.analysis_llm import credit_figures_digest

    run.result = {**run.result, "credit_narrative": {
        "text": result.narrative, "provider": provider_id, "model": model,
        "figures_digest": credit_figures_digest(credit)}}
    session.commit()

    return {"narrative": result.narrative, "provider": provider_id, "model": model}


def _localize_commentary(c: dict, locale: str) -> dict:
    """Localize a commentary payload's fixed catalog strings (headline/assessment/points and
    metric/trend labels) via the i18n table — the same table the demo path uses."""
    from app.sample.i18n_data import tr

    if locale == "en" or not c.get("metrics"):
        return c
    c["headline"] = tr(c["headline"], locale)
    c["assessment"] = tr(c["assessment"], locale)
    c["data_quality"] = tr(c["data_quality"], locale)
    c["strengths"] = [tr(s, locale) for s in c["strengths"]]
    c["weaknesses"] = [tr(w, locale) for w in c["weaknesses"]]
    for mtr in c["metrics"]:
        mtr["label"] = tr(mtr["label"], locale)
    for tnd in c.get("trends", []):
        tnd["label"] = tr(tnd["label"], locale)
    return c


@router.get("/{document_id}/commentary",
            dependencies=[Depends(require(Permission.COMMENTARY_VIEW)), Depends(authorized_document)])
def get_document_commentary(document_id: str, locale: str = Depends(output_locale),
                            basis: str = Query("consolidated"),
                            session: Session = Depends(db)) -> dict:
    """Data-driven financial commentary for a REAL document, computed from its latest
    extraction (ratios, year-on-year trends, strengths/weaknesses) — not the demo project.
    Open review items are counted from the same extraction so the assessment stays honest
    about provisional figures. Empty (valid) shape until the document is extracted."""
    from app.db.models import Document
    from app.services.commentary import build_commentary_from_rows

    run = _latest_run(session, document_id)
    if run is None or not run.result:
        return {"headline": "", "assessment": "", "metrics": [], "trends": [],
                "strengths": [], "weaknesses": [], "data_quality": "", "basis": ""}
    rows = _served_rows(run)
    # The in-force judgements are passed here too, so the data-quality prose stops counting
    # findings a human has already accepted. An accepted finding is no longer OPEN because a named
    # person examined those figures and recorded that they stand; the reason and the actor on the
    # judgement row are the record of that, and they are the only guard — this route will report
    # better data quality after a reviewer accepts breaks, which is correct and is why the
    # acceptance carries a name.
    doc = session.get(Document, document_id)
    template_def = _template_for_run(session, run)
    structural, live = _structural_for_run(session, run, rows, template_def)
    review = _build_review(rows, "", locale, run.result.get("reconciliation", []),
                           structural, template_def,
                           judgements=_inforce_judgements(session, doc), run_id=run.id,
                           cross_check=_CrossCheck.of(_line_item_set_for_run(session, run)),
                           structural_live=live)
    units = run.result.get("units") or {}
    # OUTSTANDING WORK, NOT QUEUE LENGTH. The commentary's "some reported figures are provisional
    # pending sign-off" caveat, and its refusal to call a filing's data strong, key off this number
    # — so handing it the queue's own length would make the assessment improve every time the queue
    # narrows. It just did: a mapping made at low confidence no longer raises a card, and on the
    # filing this was measured against that is 56 rows. The figures are exactly as provisional as
    # they were; only the queue changed. So the weak mappings are added back in here, where the
    # question is "how much of this should a reader trust", not "what is there to work on".
    weak = review.get("weak_mappings", 0)
    c = build_commentary_from_rows(
        rows, open_review_items=review["summary"]["open"] + weak, basis=basis,
        currency=units.get("currency") or "", units=units.get("units_label") or "")
    return _localize_commentary(c, locale)


def _judgement_history_entry(row) -> dict:
    """The state a judgement row is LEAVING, for its history list.

    Appended before every change and never removed, so an accept → withdraw → accept sequence is
    one row with two history entries rather than three rival rows a reader has to date-sort. The
    evidence goes in too: what the figures were when that verdict was recorded is the part a later
    reader cannot reconstruct.

    ``at`` is when THAT VERDICT WAS MADE, which is ``row.updated_at`` — read before this write
    touches it, so it still holds the moment the state being left was recorded. Stamping
    ``_now_iso()`` here dated every entry with the time of the CHANGE, i.e. its successor's
    timestamp: accept at 10:00 and withdraw at 15:00 and the record said the acceptance was made
    at 15:00, while 10:00 survived in no column at all (``updated_at`` is bumped by ``onupdate``
    in the same flush). Nothing serves history yet, so no screen was wrong — but the audit trail
    being accumulated was, from its first row.

    No column was added to carry this. ``db/base.py::_reconcile_schema`` back-fills the
    ``documents`` table ONLY and there is no Alembic, so a column added to ``review_judgements``
    would simply be missing from any developer database that already has the table, and every
    query selecting it would 500. ``updated_at`` is already the moment this row's current verdict
    was written, so reading it is also the answer that keeps one quantity in one place.
    """
    at = row.updated_at or row.created_at
    return {"verdict": row.verdict, "reason": row.reason or "", "actor": row.actor or "",
            "actor_role": row.actor_role or "",
            "at": at.isoformat(timespec="seconds") if at else _now_iso(),
            "evidence": row.evidence or {}, "run_id": row.run_id or ""}


def _inforce_judgements(session: Session, doc) -> list[dict]:
    """The document's IN-FORCE accepted judgements, as plain dicts.

    Only ``verdict == "accepted"`` matches. A withdrawn row is kept forever — erasing who accepted
    a break is not something an audit trail should permit — but it governs nothing.
    """
    from app.db.models import ReviewJudgement

    if doc is None:
        return []
    rows = session.execute(
        select(ReviewJudgement).where(
            ReviewJudgement.document_id == doc.id,
            ReviewJudgement.tenant_id == doc.tenant_id,
            ReviewJudgement.verdict == "accepted")
    ).scalars().all()
    return [{"subject_key": r.subject_key, "subject": r.subject or {},
             "evidence": r.evidence or {}, "reason": r.reason or "", "actor": r.actor or "",
             "actor_role": r.actor_role or "", "run_id": r.run_id or "",
             "at": (r.updated_at or r.created_at).isoformat(timespec="seconds")}
            for r in rows]


@router.get("/{document_id}/review", dependencies=[Depends(authorized_document)])
def get_document_review(document_id: str, locale: str = Depends(output_locale),
                        session: Session = Depends(db)) -> dict:
    """Real review queue for a document, derived from its latest extraction — each finding with
    its human judgement, and the coverage contract for the relations that were never evaluable.

    Both come from ONE read of ONE run: a coverage endpoint of its own could show run A's coverage
    above run B's findings.
    """
    from app.db.models import Document

    doc = session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    run = _latest_run(session, document_id)
    if run is None or not run.result:
        # The empty shape is built by the SAME function as the real one rather than hand-written
        # here: a second literal is a second answer to "what does an empty queue look like", and
        # the previous one-tab literal disagreed with the four tabs the real branch serves.
        return _build_review([], doc.filename or "document", locale, [], [], None, [], "",
                             coverage_block=_coverage_unavailable("not_extracted", locale))
    template_def = _template_for_run(session, run)
    lis = _line_item_set_for_run(session, run)
    rows = _served_rows(run)
    # The relations of the figures as they now stand, and the coverage counted from THE SAME
    # evaluation, so the band and the cards cannot describe two different sets of figures.
    structural, live = _structural_for_run(session, run, rows, template_def)
    return _build_review(rows, doc.filename or "document", locale,
                         run.result.get("reconciliation", []),
                         structural, template_def,
                         judgements=_inforce_judgements(session, doc), run_id=run.id,
                         coverage_block=_coverage_block(run, template_def, locale,
                                                        structural=structural, live=live),
                         structural_live=live,
                         # WHICH PRINTED SUBTOTALS THIS RUN'S CONFIGURATION ASKS TO BE COMPARED,
                         # and how tightly. Read off the set the run actually used, so a
                         # re-published configuration changes the comparison and not the code.
                         cross_check=_CrossCheck.of(lis),
                         # The printed row that explains a card's difference: the set's sections
                         # and the classifier's statement per page are what scope it.
                         line_item_set=lis, pages=run.result.get("pages") or [], explain=True,
                         notes=run.result.get("note_details") or [])


class JudgementBody(BaseModel):
    """An acceptance, posted with the digest the card was showing.

    The subject key travels in the BODY and never in a path: a structural finding's scope_key
    contains a "/" (services/structural_checks.py:526), so no check identifier is URL-safe.
    """

    subject_key: str
    evidence_digest: str
    reason: str = ""


@router.post("/{document_id}/review/judgements",
             dependencies=[Depends(require(Permission.REVIEW_RESOLVE)),
                           Depends(authorized_document)])
def accept_review_finding(document_id: str, body: JudgementBody,
                          locale: str = Depends(output_locale),
                          session: Session = Depends(db),
                          principal: Principal = Depends(current_principal)) -> dict:
    """Record that a named person examined a finding's figures and judged that they stand.

    "Accepted" does NOT mean the check passed. It means a human looked, and it is the distinction
    the review found missing: before this there was no way to tell "nobody has looked at this"
    from "reviewed and deemed acceptable", so a finding examined and dismissed stayed red forever.

    The posted ``evidence_digest`` must match the server's current one. An acceptance must never
    attach to figures that changed while the card was open — that is the whole reason identity is
    split into subject and evidence.

    The posted subject is resolved against EVERY check sharing it, not the first in rank order.
    Matching by subject_key alone compared the posted digest against whichever card sorted first,
    so of two findings on one subject the second was told "the figures changed while this card was
    open" — quoting the other line's figures — on every retry, forever. And a subject whose
    findings disagree about their evidence is refused outright: see
    ``judgement.apply_judgements`` for why no judgement may be attributed there at all.
    """
    from sqlalchemy.exc import IntegrityError

    from app.db.models import Document, ReviewJudgement

    run = _latest_run(session, document_id)
    if run is None or not run.result:
        raise HTTPException(status_code=404, detail={"error": "no_run"})
    if not body.reason.strip():
        # An acceptance with no stated reason is an unsigned claim: the actor is recorded either
        # way, but what they concluded is the part a later reader needs.
        raise HTTPException(status_code=422, detail={"error": "reason_required"})

    doc = session.get(Document, document_id)
    # One build, in the request locale. No separate English rebuild is needed because identity is
    # locale-free by construction — see services/judgement.py.
    # The cards as GET /review serves them — the same rows and the same evaluation of the
    # relations — or a digest the reviewer was shown could never match the one checked here.
    template_def = _template_for_run(session, run)
    rows = _served_rows(run)
    structural, live = _structural_for_run(session, run, rows, template_def)
    review = _build_review(rows, doc.filename or "document", locale,
                           run.result.get("reconciliation", []),
                           structural, template_def,
                           judgements=_inforce_judgements(session, doc), run_id=run.id,
                           structural_live=live)
    group = [c for c in review["checks"] if c["subject_key"] == body.subject_key]
    if not group:
        raise HTTPException(status_code=404, detail={"error": "finding_not_found",
                                                    "subject_key": body.subject_key})
    if any(c["conflict"] for c in group):
        # The identity scheme failed for this subject. Refusing is the honest answer: accepting
        # would write one reviewer's verdict against figures they demonstrably did not see, and
        # there is no way to tell from the request which of the group they were looking at.
        raise HTTPException(status_code=409, detail={
            "error": "subject_conflict", "subject_key": body.subject_key, "count": len(group),
            "evidence_digests": sorted({c["evidence_digest"] for c in group}),
            "note": group[0]["conflict_note"]})
    check = next((c for c in group if c["evidence_digest"] == body.evidence_digest), None)
    if check is None:
        # Every card on this subject carries one digest (the group is not a conflict), so quoting
        # the first is quoting the figures now on screen — not another line's.
        current = group[0]
        raise HTTPException(status_code=409, detail={
            "error": "evidence_changed",
            "current": {"evidence_digest": current["evidence_digest"],
                        "status": current["status"],
                        "accepted_rows": _evidence_rows(current["subject"], current["evidence"],
                                                        locale)}})

    reason = body.reason.strip()[:2000]

    def _current_row():
        return session.execute(
            select(ReviewJudgement).where(
                ReviewJudgement.document_id == doc.id,
                ReviewJudgement.tenant_id == doc.tenant_id,
                ReviewJudgement.subject_key == body.subject_key)).scalars().first()

    def _record(row) -> None:
        row.subject = check["subject"]
        row.evidence = check["evidence"]
        row.context = check.get("context") or {}
        row.verdict = "accepted"
        row.reason = reason
        row.actor = principal.username
        row.actor_role = principal.role.value
        row.run_id = run.id
        flag_modified(row, "history")

    row = _current_row()
    if row is not None:
        row.history = [*(row.history or []), _judgement_history_entry(row)]
        _record(row)
        session.commit()
    else:
        new = ReviewJudgement(tenant_id=doc.tenant_id, document_id=doc.id,
                              subject_key=body.subject_key, history=[])
        session.add(new)
        _record(new)
        try:
            session.commit()
        except IntegrityError:
            # REVIEWER and ADMIN both hold REVIEW_RESOLVE, so two people can POST for the same
            # subject at the same instant: both SELECTs return None and the loser's INSERT
            # violates uq_judgement_subject. Letting that surface was a 500 with the reviewer's
            # typed reason thrown away. The loser's acceptance is instead recorded onto the row
            # that won, exactly as a second sequential POST would be — the winner's verdict is
            # appended to `history`, so neither judgement is lost.
            session.rollback()
            row = _current_row()
            if row is None:
                # The unique constraint fired and yet nothing is there to record onto: the write
                # failed for a reason this handler does not understand, so say so rather than
                # reporting an acceptance that was never stored.
                raise HTTPException(status_code=409, detail={
                    "error": "judgement_write_conflict",
                    "subject_key": body.subject_key}) from None
            row.history = [*(row.history or []), _judgement_history_entry(row)]
            _record(row)
            session.commit()
    # No summary and no check comes back: the client invalidates and refetches, so every count on
    # the screen keeps exactly one origin.
    return {"ok": True, "subject_key": body.subject_key, "status": "accepted"}


@router.delete("/{document_id}/review/judgements/{subject_key}",
               dependencies=[Depends(require(Permission.REVIEW_RESOLVE)),
                             Depends(authorized_document)])
def withdraw_review_judgement(document_id: str, subject_key: str,
                              session: Session = Depends(db),
                              principal: Principal = Depends(current_principal)) -> dict:
    """Withdraw an acceptance. ``subject_key`` is 64 hex characters, so it IS URL-safe.

    The row is never deleted — the verdict flips and the prior state is appended to ``history``.

    Deliberately NOT refused on a conflicted subject, unlike acceptance: a judgement that can no
    longer be attributed to one finding is precisely the one a reviewer needs to be able to take
    back, and withdrawing it puts a name against nothing.
    """
    from app.db.models import Document, ReviewJudgement

    doc = session.get(Document, document_id)
    row = session.execute(
        select(ReviewJudgement).where(
            ReviewJudgement.document_id == doc.id,
            ReviewJudgement.tenant_id == doc.tenant_id,
            ReviewJudgement.subject_key == subject_key,
            ReviewJudgement.verdict == "accepted")).scalars().first()
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "no_judgement"})
    row.history = [*(row.history or []), _judgement_history_entry(row)]
    row.verdict = "withdrawn"
    row.actor = principal.username
    row.actor_role = principal.role.value
    flag_modified(row, "history")
    session.commit()
    return {"ok": True, "subject_key": subject_key, "withdrawn": True}


class RemapBody(BaseModel):
    """A row re-mapped by hand onto a different template line.

    ``row_ref`` travels in the BODY for the same reason a subject key does: it is a hash, and the
    thing it identifies is a row rather than a resource with a URL of its own.
    """

    row_ref: str
    # "" un-maps the row: the analyst's judgement that this printed line belongs to no template
    # concept at all, which is the exact inverse of the action and the only way back from a re-map
    # that started from unmapped.
    canonical_key: str = ""
    reason: str = ""


@router.post("/{document_id}/review/remap",
             dependencies=[Depends(require(Permission.EXTRACTION_EDIT)),
                           Depends(authorized_document)])
def remap_review_row(document_id: str, body: RemapBody, locale: str = Depends(output_locale),
                     session: Session = Depends(db),
                     principal: Principal = Depends(current_principal)) -> dict:
    """Re-file one printed row onto a different template line — resolving a review finding.

    The queue's two row-shaped findings both END here. An unmapped row's fix text has always read
    "Pick the correct template line item" and a low-confidence row's "Confirm the concept is correct
    or reassign it", and until this there was nothing on either card that could do it: the only write
    the screen offered was the sign flip, and the only value endpoint is keyed on the canonical key an
    unmapped row does not have.

    THE ROW IS FOUND BY ``_row_ref``, and an ambiguous ref is REFUSED rather than resolved to the
    first match. Two rows can share an anchor — the fallback for a page with no label geometry is the
    printed line's vertical band, and two sub-tables on one baseline collide — and writing a concept
    onto the wrong one of those would move a real figure onto a concept nobody chose, invisibly,
    because the card the analyst was reading would disappear either way. ``apply_judgements`` refuses
    to attribute an acceptance in exactly this case; so does this.

    The target must be a line the RUN'S OWN template defines and must not be a calculated subtotal —
    the same two conditions ``_remap_targets`` applies to what the card offers, checked again here
    because a client is not a gate.

    Recorded, not silent: the row keeps ``remap`` naming where it came from, who moved it and why, its
    method becomes ``manual_remap``, and its confidence goes to 1.0 — a human decision is the
    strongest evidence in the system, and leaving the old score would leave the low-confidence finding
    on screen after the analyst answered it. The previous key is kept, so re-mapping back (or to "")
    is the way out and no state is lost.
    """
    from app.db.models import Document

    doc = session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    run = _latest_run(session, document_id)
    if run is None or not run.result:
        raise HTTPException(status_code=404, detail="No extraction run yet for this document")
    ref = (body.row_ref or "").strip()
    if not ref:
        raise HTTPException(status_code=422, detail="row_ref is required")

    result = dict(run.result)
    rows = result.get("rows", [])
    matches = [r for r in rows if _row_ref(r) == ref]
    if not matches:
        raise HTTPException(status_code=404,
                            detail="No extracted row matches that reference. Reload the queue: the "
                                   "document may have been re-extracted since it was rendered.")
    if len(matches) > 1:
        # Honest refusal over a coin flip — see the docstring.
        raise HTTPException(
            status_code=409,
            detail=f"{len(matches)} extracted rows share that reference, so which one to re-map "
                   "cannot be decided. Re-map from the Workspace, where the rows are listed "
                   "separately.")

    key = (body.canonical_key or "").strip()
    target = matches[0]
    prior = target.get("canonical_key") or ""
    if prior == key:
        raise HTTPException(status_code=409,
                            detail=f"That row is already mapped to '{key}'." if key
                                   else "That row is already unmapped.")
    template_def = _template_for_run(session, run)
    if key:
        allowed = {t["canonical_key"] for t in _remap_targets(template_def, locale)}
        if key not in allowed:
            raise HTTPException(
                status_code=422,
                detail=f"'{key}' is not a line this run's template offers as a re-map target. "
                       "Calculated subtotals and section headers are excluded.")

    target["canonical_key"] = key or None
    target["mapping_method"] = "manual_remap" if key else "manual_unmap"
    target["mapping_confidence"] = 1.0 if key else None
    # THE SECTION TAG FOLLOWS THE CONCEPT, here and in the segmentation store. A row's analyst
    # section is derived from the concept it maps to, so a re-map that left the tag alone would
    # serve a row whose figure is now a current liability under Non-current liabilities — and the
    # tag is the thing a reader groups by, so the error would be invisible in the row itself.
    #
    # Both places, because they are joined on the row id and disagree loudly if only one moves: the
    # row carries the tag it is served with, and ``result["buckets"]`` carries the membership the
    # bucket screens read. Nothing else about the segmentation is recomputed — a re-map is one row
    # changing its mind, not a reason to re-run a stage over the document.
    unavailable = _retag_row(result, target, key, session, run)
    target["remap"] = {"from": prior, "to": key, "reason": body.reason.strip()[:2000],
                       "by": getattr(principal, "username", "") or "", "at": _now_iso()}
    # On the ROW's flags, not only in the payload: the export and the statement inspector both read
    # row flags, so a figure moved by hand says so wherever it is read.
    flags = [f for f in (target.get("flags") or []) if not f.startswith("remapped_by_reviewer:")]
    flags.append(f"remapped_by_reviewer:{prior or 'unmapped'}->{key or 'unmapped'}")
    # The findings the old mapping raised are answered by the analyst's decision, so the flags that
    # raise them go with it. Left behind, the row would arrive at the queue re-mapped AND still
    # low-confidence, which reads as the action having failed.
    if key:
        flags = [f for f in flags if f != "low_mapping_confidence"]
    target["flags"] = flags
    remap_event = _append_correction(
        result, action="remap", slot=ref, before=prior, after=key,
        reason=target["remap"]["reason"], by=target["remap"]["by"])
    for v in target.get("values") or []:
        conf = v.get("confidence")
        if isinstance(conf, dict):
            v["confidence"] = {**conf, "mapping": 1.0 if key else conf.get("mapping"),
                               "flags": [f for f in (conf.get("flags") or [])
                                         if not (key and f == "low_mapping_confidence")]}

    result["rows"] = rows
    run.result = result
    flag_modified(run, "result")
    session.commit()
    _audit_correction(document_id, run, remap_event)
    # The re-map SUCCEEDED either way — the concept moved and is recorded. What can be missing is
    # the section tag that follows it, and only because the rulebook this run pinned cannot be read
    # back. Reported in the coverage-band idiom ({"available": ..., "reason": ...}) so the screen can
    # say so instead of showing a section-less row under Others with nothing to explain it.
    return {"ok": True, "row_ref": ref, "label": target.get("source_label") or "",
            "from": prior, "to": key, "remap": target["remap"],
            "section": target.get("section"),
            "rulebook": {"available": not unavailable, "reason": unavailable}}


def _retag_row(result: dict, row: dict, key: str, session, run) -> str:
    """Move one row's analyst-section tag, and its membership in the stored segmentation, to the
    section its NEW concept belongs to. A row re-mapped to nothing loses its tag with its concept.

    Returns why the tag could NOT be derived from the concept ("" when it was): with no readable
    rulebook there is no section for the key, so the row lands section-less under Others — which
    looks exactly like a concept that genuinely has no section. The caller puts the reason on the
    response so the screen can say "rulebook unavailable" rather than showing a silent Others.
    """
    from app.core.models.enums import PrintedIn
    from app.services.buckets import BUCKET_LABELS, bucket_of

    ont, why = _run_rulebook(session, run)
    section = None
    declared = None
    if key and ont is not None:
        concept = next((m for m in ont.mappings if m.canonical_key == key), None)
        if concept is not None:
            section = (concept.section_scope or [None])[0]
            declared = concept.analyst_bucket
    # Only a re-map TO a concept can be degraded by an unreadable rulebook. An UNMAP is section-less
    # by design ("a row re-mapped to nothing loses its tag with its concept"), so reporting a reason
    # there would name a cause for something that is not an effect.
    unavailable = why if (key and ont is None) else ""
    if unavailable:
        logger.warning("re-map to %s tagged without a rulebook for run %s: %s",
                       key, getattr(run, "id", ""), unavailable)
    bucket = None
    if key:
        bucket, _why = bucket_of(section, None, declared)
    row["section"] = section
    row["bucket"] = bucket
    row["bucket_label"] = BUCKET_LABELS.get(bucket or "")

    store = result.get("buckets")
    if not isinstance(store, dict):
        return unavailable
    row_id = row.get("id")
    if not row_id:
        return unavailable
    # THE TAG FOLLOWS THE CONCEPT; THE FACE MEMBERSHIP DOES NOT FOLLOW A NOTE ROW. A row printed
    # inside a note is not a face row whatever concept a reviewer maps it to — the same test
    # ``segment_source`` applies, and for the same reason: a note's lines sum to a figure the face
    # already reports, so counting one as a face row puts the note's money in the section twice,
    # once through the note and once through the row. The queue does offer a re-map on such a row
    # (an unmapped card is raised for any row), so this is reachable and not theoretical.
    if (row.get("printed_in") or "") == PrintedIn.NOTES.value:
        return unavailable
    for seg in store.get("segments") or []:
        ids = seg.get("face_item_ids") or []
        if row_id in ids:
            seg["face_item_ids"] = [i for i in ids if i != row_id]
    # The measurement of what nothing could place is membership too, and it leaves with the rest: a
    # row a human has just placed is not a row nothing placed. Left behind it would be counted as
    # uncovered by the index AND served with ``unresolved: true`` under the row's new section, so
    # the analyst's own correction would read on screen as having failed. The unmapped branch below
    # puts it back.
    store["unresolved_face_item_ids"] = [i for i in (store.get("unresolved_face_item_ids") or [])
                                         if i != row_id]
    if bucket:
        for seg in store.get("segments") or []:
            if seg.get("bucket") == bucket:
                seg["face_item_ids"] = list(seg.get("face_item_ids") or []) + [row_id]
                if section and section not in (seg.get("sections") or []):
                    seg["sections"] = sorted((seg.get("sections") or []) + [section])
    else:
        # Unmapped: it belongs to Others, and to the measurement that says Others holds it because
        # nothing placed it rather than because it belongs there.
        for seg in store.get("segments") or []:
            if seg.get("bucket") == "others":
                seg["face_item_ids"] = list(seg.get("face_item_ids") or []) + [row_id]
        store["unresolved_face_item_ids"] = list(
            store.get("unresolved_face_item_ids") or []) + [row_id]
    result["buckets"] = store
    return unavailable


class LineItemEdit(BaseModel):
    value: float | None = None
    formula: str = ""
    period: str = "current"
    # Which set of figures is being edited. Without it every edit landed on the consolidated
    # column, so an analyst working the standalone statement saw nothing change.
    basis: str = "consolidated"
    # WHY the figure was changed. A manual value overrides what the document says and what the
    # template computes, so the reason it was overridden is part of the record — it travels with
    # the row, into the export, and to whoever reviews the spread after the analyst.
    comment: str = ""


def _template_concept(template_def: dict | None, canonical_key: str,
                      locale: str = "en") -> tuple[str, str] | None:
    """``(label, role)`` for a canonical key the template defines, else None."""
    for stmt in (template_def or {}).get("statements", []):
        for sec in stmt.get("sections") or []:
            for c in sec.get("children") or []:
                if c.get("canonical_key") == canonical_key:
                    label = (c.get("label_i18n") or {}).get(locale) or c.get("label") \
                        or canonical_key
                    return label, (c.get("role") or "line")
    return None


def _slot_id(basis: str, period: str) -> str:
    return f"{basis}/{period}"


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _append_correction(result: dict, *, action: str, slot: str, before, after,
                       reason: str = "", by: str = "") -> dict:
    """Append one correction event to the run's ``history`` and return it.

    The history is append-only: an edit, a re-map, a revert and a comment change each ADD an event,
    so the figure an analyst typed on Monday and replaced on Tuesday is still on the record, and a
    revert is an event rather than an eraser. ``before``/``after`` are what the slot held either side
    of the action (a list of values for a row-wide revert, a key for a re-map).
    """
    event = {"action": action, "slot": slot, "before": copy.deepcopy(before),
             "after": copy.deepcopy(after), "reason": (reason or "")[:2000], "by": by or "",
             "at": _now_iso(), "seq": len(result.get("history") or []) + 1}
    result["history"] = [*(result.get("history") or []), event]
    return event


def _audit_correction(document_id: str, run, event: dict) -> None:
    """The same event on the audit trail, under the document, after the run's commit.

    The trail's ``run_id`` is unique per entry, so a correction is keyed by the run it corrects plus
    its place in that run's history. No tokens and no duration: a correction spends nothing.
    """
    from app.services import audit

    audit.record(document_id, audit.AuditEntry(
        run_id=f"{run.id}:correction:{event['seq']}"[:128], entity=event["slot"][:255],
        action=f"correction_{event['action']}", provider="", model="",
        input_tokens=None, output_tokens=None, status="succeeded",
        actor=str(event.get("by") or "")))


@router.patch("/{document_id}/line-items/{canonical_key:path}",
              dependencies=[Depends(require(Permission.EXTRACTION_EDIT)), Depends(authorized_document)])
def edit_document_line_item(document_id: str, canonical_key: str, body: LineItemEdit,
                            session: Session = Depends(db),
                            principal: Principal = Depends(current_principal)) -> dict:
    """Edit one figure of a real extraction: a concept, in one basis, for one period.

    Three cases, all of which an analyst hits in the grid, and all of which used to fail
    silently:

    * the concept was extracted once — the ordinary case, the value is overlaid on that row;
    * SEVERAL printed lines map to the concept (a section's "Others", three depreciation
      lines) and the grid shows their sum — a typed figure then REPLACES that sum rather than
      joining it, so what was entered is what appears;
    * the template defines the line but the document never yielded it (a blank row in the
      grid) — the figure is recorded as a manual entry against that concept instead of 404ing.

    The overlay is persisted onto the latest run, so the statement, export, checks and review
    all read it; the machine-extracted numbers are snapshotted first so a revert is exact.
    """
    from app.db.models import Document

    if session.get(Document, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    run = _latest_run(session, document_id)
    if run is None or not run.result:
        raise HTTPException(status_code=404, detail="No extraction run yet for this document")
    if body.basis not in ("consolidated", "standalone"):
        raise HTTPException(status_code=422, detail=f"Unknown basis '{body.basis}'")
    result = dict(run.result)
    rows = result.get("rows", [])
    group = [r for r in rows if r.get("canonical_key") == canonical_key]
    if group:
        # The whole concept's manual figure lives on ONE row — its first, in run order — which
        # is the row the statement view and the export look to for an override. Every other
        # contributing line keeps its printed figure, so the composition stays auditable.
        target = group[0]
    else:
        concept = _template_concept(_template_for_run(session, run), canonical_key)
        if concept is None:
            raise HTTPException(
                status_code=404,
                detail=f"'{canonical_key}' is neither in this extraction nor in its template")
        label, role = concept
        target = {"canonical_key": canonical_key, "source_label": label, "role": role,
                  "values": [], "mapping_method": "manual", "mapping_confidence": None,
                  # Entered by hand rather than read off the page: a revert removes the row
                  # entirely instead of restoring a figure that never existed.
                  "manual": True}
        rows.append(target)

    values = target.setdefault("values", [])
    # Snapshot the machine-extracted values ONCE, before this concept's first edit, so a revert
    # restores the original numbers exactly (edits are overlays, never a lossy overwrite). The
    # WHOLE list is copied rather than a (basis, period) → value map: a row can legitimately hold
    # two values that share a basis and period label, and a map would collapse them and hand both
    # the same figure back on revert.
    if not target.get("edited"):
        target["_original"] = copy.deepcopy(values)

    # The slot the grid shows for this (basis, period) — matched by the period it names, so an
    # edit to the prior column cannot land on the current one (or vice versa).
    slot = slot_for(target, body.basis, body.period)
    if slot is None:
        slot = {"period_label": body.period, "basis": body.basis, "value": None,
                "provenance": None}
        values.append(slot)
    value_before = slot.get("value")
    comment_before = ((target.get("edit_comments") or {})
                      .get(_slot_id(body.basis, body.period)) or {}).get("text", "")

    # A formula drives the value: evaluate it against the other line items (same basis and
    # period), so a real formula shows its computed result. If a formula is given alongside an
    # explicit value and can't be evaluated (e.g. free-form references), the explicit value
    # stands and the formula is kept as an annotation. A formula-ONLY edit that can't evaluate
    # is a 422.
    computed: float | None = None
    formula_error: str | None = None
    if body.formula and body.formula.strip().lstrip("=").strip():
        from app.services.formula import FormulaError, evaluate, reevaluate

        # The figures as the grid shows them, other formula lines evaluated again included.
        shown = reevaluate(rows)

        def _resolve(name: str) -> float:
            # Resolve a reference the way the grid renders it: the concept's figure, summed
            # across every printed line that maps to it (or its own manual override).
            n = _concept_value([r for r in shown if r.get("canonical_key") == name],
                               body.basis, body.period)
            if n is None:
                raise KeyError(name)
            return n

        try:
            computed = evaluate(body.formula, _resolve)
        except FormulaError as exc:
            formula_error = str(exc)

    if computed is not None:
        new_val = computed
    elif body.value is not None:
        new_val = body.value            # explicit value stands; formula kept as annotation
    elif formula_error is not None:
        raise HTTPException(status_code=422,
                            detail={"error": "bad_formula", "message": formula_error})
    else:
        new_val = None
    if new_val is None:
        slot["value"] = None
    else:
        fv = float(new_val)
        slot["value"] = str(int(fv)) if fv == int(fv) else str(fv)
    slot.setdefault("basis", body.basis)
    slot_id = _slot_id(body.basis, body.period)
    # WHICH SLOT THE FORMULA DRIVES, so a reader can evaluate it again when a line it names changes
    # (`services.formula.reevaluate`). Only a formula that produced this figure drives it: one kept
    # beside an explicit value it could not evaluate is an annotation. A row edited before the
    # record existed carries its one formula onto the slot it drove, where that is known.
    from app.services.formula import stored_formulas

    formulas = stored_formulas(target)
    if computed is not None:
        formulas[slot_id] = body.formula
    else:
        formulas.pop(slot_id, None)
    if formulas:
        target["formulas"] = formulas
    else:
        target.pop("formulas", None)
    target["formula"] = body.formula or None
    target["edited"] = True
    # Which figures were typed, so an edit to one basis doesn't claim the other.
    target["edited_slots"] = sorted(set(target.get("edited_slots") or []) | {slot_id})
    comments = dict(target.get("edit_comments") or {})
    if body.comment.strip():
        comments[slot_id] = {"text": body.comment.strip()[:2000],
                             "by": getattr(principal, "username", "") or "",
                             "at": _now_iso()}
    else:
        # Clearing the box removes the note rather than leaving a stale reason on a new figure.
        comments.pop(slot_id, None)
    if comments:
        target["edit_comments"] = comments
    else:
        target.pop("edit_comments", None)

    # THE CORRECTION ON THE RECORD. The slot overlay above is the figure in force; the history is
    # every figure that was ever in force, so an edit that replaces an earlier edit does not erase it.
    by = getattr(principal, "username", "") or ""
    comment_after = (comments.get(slot_id) or {}).get("text", "")
    events = []
    if slot["value"] != value_before or computed is not None:
        events.append(_append_correction(result, action="edit", slot=f"{canonical_key}|{slot_id}",
                                         before=value_before, after=slot["value"],
                                         reason=comment_after, by=by))
    if comment_after != comment_before:
        events.append(_append_correction(result, action="comment",
                                         slot=f"{canonical_key}|{slot_id}",
                                         before=comment_before, after=comment_after,
                                         reason=comment_after, by=by))
    result["rows"] = rows
    run.result = result
    flag_modified(run, "result")
    session.commit()
    for ev in events:
        _audit_correction(document_id, run, ev)
    return {"ok": True, "canonical_key": canonical_key, "basis": body.basis,
            "period": body.period, "value": slot["value"], "formula": target.get("formula"),
            "status": "edited", "label": target.get("source_label") or "",
            "comment": (target.get("edit_comments") or {}).get(slot_id, {}).get("text", ""),
            # What the grid will now show for this concept, so the caller can confirm the
            # figure it typed is the figure that took effect.
            "current": _concept_value(group or [target], body.basis, "current"),
            "prior": _concept_value(group or [target], body.basis, "prior"),
            "combined_from": len(group) if len(group) > 1 else 0}


@router.delete("/{document_id}/line-items/{canonical_key:path}",
               dependencies=[Depends(require(Permission.EXTRACTION_EDIT)), Depends(authorized_document)])
def revert_document_line_item(document_id: str, canonical_key: str,
                              session: Session = Depends(db),
                              principal: Principal = Depends(current_principal)) -> dict:
    """Revert an edited line item to its original machine-extracted values, dropping the
    manual value(s) and formula. A line that only ever existed as a manual entry is removed."""
    from app.db.models import Document

    if session.get(Document, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    run = _latest_run(session, document_id)
    if run is None or not run.result:
        raise HTTPException(status_code=404, detail="No extraction run yet for this document")
    result = dict(run.result)
    rows = result.get("rows", [])
    target = next((r for r in rows
                   if r.get("canonical_key") == canonical_key and r.get("edited")), None)
    if target is None:
        target = next((r for r in rows if r.get("canonical_key") == canonical_key), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Line item not found in this run")
    if not target.get("edited"):
        return {"ok": True, "canonical_key": canonical_key, "reverted": False, "status": None}

    # The revert is an EVENT, not an eraser: what the row held before it, and what it holds after,
    # go on the history beside the edits it undoes — the edits themselves stay there.
    values_before = copy.deepcopy(target.get("values") or [])
    if target.get("manual"):
        # Nothing to restore: the line came from the analyst, not the document.
        rows = [r for r in rows if r is not target]
    else:
        original = target.get("_original")
        if isinstance(original, dict):
            # Runs edited before the snapshot was a full list: restore by period label alone.
            for v in target.get("values") or []:
                if v.get("period_label") in original:
                    v["value"] = original[v["period_label"]]
        elif original is not None:
            # Restore the machine-extracted values wholesale. Slots that exist only because an
            # edit created them are not in the snapshot and go away with the edit.
            target["values"] = copy.deepcopy(original)
        target.pop("_original", None)
        target.pop("formula", None)
        target.pop("formulas", None)
        target["edited"] = False
        target.pop("edited_slots", None)
        target.pop("edit_comments", None)

    event = _append_correction(
        result, action="revert", slot=canonical_key, before=values_before,
        after=[] if target.get("manual") else copy.deepcopy(target.get("values") or []),
        reason="", by=getattr(principal, "username", "") or "")
    result["rows"] = rows
    run.result = result
    flag_modified(run, "result")
    session.commit()
    _audit_correction(document_id, run, event)
    return {"ok": True, "canonical_key": canonical_key, "reverted": True, "status": None}


@router.get("/{document_id}/export",
            dependencies=[Depends(require(Permission.EXPORT_RUN)), Depends(authorized_document)])
def export_document(
    document_id: str,
    fmt: str = Query("excel", pattern="^(excel|json|csv|workbook)$"),
    layout: str = Query("statement", pattern="^(statement|flat)$"),
    locale: str = Depends(output_locale),
    include: str | None = Query(None),
    units: str | None = Query(None),
    run_id: str | None = Query(None),
    basis: str | None = Query(None, pattern="^(standalone|consolidated)$"),
    session: Session = Depends(db),
) -> Response:
    """Export a real document's extracted, mapped line items as Excel or JSON, built from
    the latest run (not the demo project).

    Excel supports two layouts: ``statement`` (default) mirrors the run's template —
    sections, subtotals, totals, ordering, localized labels, consolidated + standalone
    side by side; ``flat`` is one row per line item. ``include`` is a comma-separated set of
    optional analysis sheets to add (note_details, ratios, disclosures) — omit for all. JSON
    carries the line items with formulas plus a derived-analysis block. CSV is the plainest
    form: a single sheet, a row per line item and a column per figure — two columns for a filing
    that printed one column of figures, three for one that printed two years, wider again when it
    printed Group and Company as well — for a reader that is another program rather than a person
    (``layout`` and ``include`` do not apply to it: it has no sections to shape and no room for
    analysis sheets).

    ``workbook`` is the TEMPLATE'S OWN WORKBOOK filled in, for a template that ships one (ICON:
    the Company v3 workbook; `services.export_workbook`) — one basis per file, ``basis`` choosing
    which (default: standalone where the run has it), and ``units`` the denomination it is written
    in. A 404 for a run whose template ships none."""
    from app.db.models import Document
    from app.services.export import (
        build_rows_csv, build_rows_json, build_rows_xlsx, build_statement_workbook, units_scale,
    )

    doc = session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    run = _run_for_read(session, document_id, run_id)
    if run is None or not run.result:
        raise HTTPException(status_code=404, detail="No extraction run yet for this document")
    rows = _served_rows(run)
    name = (doc.filename or "extract").rsplit(".", 1)[0]
    include_set = ({p.strip() for p in include.split(",") if p.strip()}
                   if include is not None else None)
    # Present in a chosen unit only when the source scale was detected (never guess).
    src_units = run.result.get("units")
    scale, unit_label = units_scale(src_units, units)
    ccy = (src_units or {}).get("currency")
    caption = (f"Amounts in {ccy + ' ' if ccy else ''}{unit_label}" if unit_label else None)
    # The stored LLM narrative, while the figures it was written from are the ones exported.
    narrative = _narrative_in_force(run, rows, template_def=_template_for_run(session, run))[0]
    if fmt == "workbook":
        from app.services.export_workbook import (
            build_template_workbook, has_workbook, workbook_filename)

        workbook_template = _template_for_run(session, run)
        if not has_workbook(workbook_template):
            raise HTTPException(status_code=404,
                                detail="This run's template has no workbook to fill")
        data = build_template_workbook(rows, workbook_template,
                                       line_item_set=_line_item_set_for_run(session, run),
                                       basis=basis, units=units, source_units=src_units,
                                       entity=run.result.get("entity"))
        fname = workbook_filename(name, workbook_template)
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'})
    if fmt == "csv":
        # Branched before the template and coverage are resolved because this format carries
        # neither, and the resolution is not free. It carries no validation caption either: a grid
        # of figures has nowhere to put one, which is the same position the flat workbook layout is
        # in — the statement workbook is where that banner belongs, because that is the artifact
        # that otherwise looks fully checked. `layout` and `include` are accepted and ignored: the
        # sheet's width is decided by what the filing printed, not by a request parameter.
        data = build_rows_csv(rows, locale=locale, scale=scale)
        return Response(content=data, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    # Resolved BEFORE the format branch so both the workbook and the JSON carry it, and read through
    # the same `_coverage_block` the review screen is served — a second computation here is how the
    # sheet and the queue would come to disagree about whether anything was checked.
    export_template = _template_for_run(session, run)
    structural, live = _structural_for_run(session, run, rows, export_template)
    coverage = _coverage_block(run, export_template, locale, structural=structural, live=live)
    if fmt == "json":
        data = build_rows_json(rows, filename=doc.filename or "document",
                               disclosures=run.result.get("disclosures", []),
                               note_details=run.result.get("note_details", []),
                               reconciliation=run.result.get("reconciliation", []), locale=locale,
                               credit_narrative=narrative,
                               netting_rules=run.result.get("netting") or [],
                               coverage=coverage, template_def=export_template)
        return Response(content=data, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}.json"'})

    template_def = export_template
    if layout == "statement" and template_def:
        data = build_statement_workbook(rows, template_def, locale=locale,
                                        filename=doc.filename or "document",
                                        disclosures=run.result.get("disclosures", []),
                                        note_details=run.result.get("note_details", []),
                                        reconciliation=run.result.get("reconciliation", []),
                                        include=include_set, scale=scale, units_caption=caption,
                                        credit_narrative=narrative, coverage=coverage,
                                        # The configuration itself, for the Line Items sheet: every
                                        # configured line including the sub-lines, which no other
                                        # sheet can show because they are not template nodes.
                                        line_item_set=_line_item_set_for_run(session, run))
    else:
        data = build_rows_xlsx(rows, filename=doc.filename or "document", scale=scale)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'},
    )


_PAGE_CLS = {"face": "Statement face", "notes": "Notes", "other": "Other",
             "cover": "Cover", "toc": "Contents", "unknown": "Unclassified"}


def _conf_cat(c) -> tuple[str, int | None]:
    """A measured confidence as (badge category, MEASURED percentage).

    The percentage is ``None`` when there is no confidence to report, and callers serve that absence
    rather than a number. It used to be 60 — a figure derived from nothing, standing where the
    measured one belongs: a page with no classification confidence was served as 'med', and the
    client's per-CATEGORY literal then printed "78%" over it. A category is a bucket of a
    measurement, so it can never be printed as one.
    """
    if not isinstance(c, (int, float)):
        return "med", None
    pct = round(c * 100)
    return ("high" if c >= 0.85 else "med" if c >= 0.7 else "low"), pct


def _default_scope(pages: list[dict]) -> set[int]:
    """Pages extraction would target by default — the classified face/notes pages."""
    return {(p.get("index", 0) or 0) for p in pages if p.get("kind") in ("face", "notes")}


def _scope_reason_of(page: dict, reader: dict | None) -> tuple[dict | None, dict | None]:
    """Why a page has its entity, and the title-band conflict if there is one — the classifier's
    ``scope_reason`` / ``scope_conflict`` (and a person's correction), or, where the latest run's
    reader decided it from the page's own rows, that run's (``reader``: its page evidence)."""
    ev = page.get("evidence") or {}
    reason, conflict = ev.get("scope_reason"), ev.get("scope_conflict")
    if reader:
        if (reader.get("scope_reason") or {}).get("by") == "reader":
            reason = reader["scope_reason"]
        if conflict is None and (reader.get("scope_conflict") or {}).get("by") == "reader":
            conflict = reader["scope_conflict"]
    return reason, conflict


def _build_pages(pages: list[dict], scope: list[int] | None = None,
                 overrides: list[dict] | None = None, *, fmt: str | None = None,
                 sections_off: list[str] | None = None, last_run: dict | None = None,
                 reader: dict[int, dict] | None = None) -> dict:
    """PagesResponse from the document's real classified pages. Inclusion reflects the user's
    persisted scope when set; otherwise the default (face/notes are in scope, the rest are
    skipped).

    Served WITH the person's page corrections applied (`services.page_overrides`), because that is
    how the next run will read the pages; each card carries its `parts` — the override's, or the
    classifier's own cut in the same form — so the screen edits the reading it will get.

    WHAT EACH PAGE IS READ FOR, by the reader's own rule (`services.page_reading`): `reads` on
    every card, the five `sections` with their pages, and `read`, the count of pages a run reads.
    A PDF only: a workbook or an image is read sheet by sheet or whole, and nothing on Page Scope
    changes that, so their cards carry `reads: null` and there are no sections. `last_run` is the
    latest run and whether it read the pages as they now are; `locked` while it is running.

    WHY EACH PAGE HAS ITS ENTITY: `scope_reason` on every card (`stages.classify._scope_reason`
    lists the rules) and `scope_conflict` where the title and the column headings disagree. A
    Company-only line on an untitled-entity page is decided by the reader, run by run, so that reason
    comes from ``reader`` — the latest run's page evidence, given only when that run read the pages
    as they now are."""
    from app.services.page_overrides import apply_to_page_dicts, classifier_parts
    from app.services.page_sections import build as build_sections

    if overrides:
        pages = apply_to_page_dicts(pages, overrides)
    overridden = {o["page"] for o in overrides or []}
    chosen = set(scope) if scope is not None else _default_scope(pages)
    cards = []
    for p in pages:
        kind = p.get("kind", "unknown")
        idx = p.get("index", 0) or 0
        included = idx in chosen
        cat, pct = _conf_cat(p.get("classification_confidence"))
        reason, conflict = _scope_reason_of(p, (reader or {}).get(idx))
        cards.append({
            "no": idx + 1,
            "kind": normalise_kind(kind),
            "cls": _PAGE_CLS.get(kind, kind.title()),
            "sub": "in scope" if included else "skipped",
            "conf": cat,
            # THE MEASURED PERCENTAGE, SERVED BESIDE THE CATEGORY. The classifier's score was
            # computed here and thrown away (`cat, _ = …`), so the screen printed a literal per
            # CATEGORY instead — a page scored 0.40 rendered "54%" and a page with no score at all
            # rendered "78%". `null` where the classifier reported nothing: the screen has to say so
            # rather than print a number, and it cannot say so if the payload does not distinguish.
            "conf_pct": pct,
            "included": included,
            "scan": "scanned" if p.get("source_kind") == "scanned" else "native",
            # The page's own printed folio, when it prints one. `no` above is the position in the
            # FILE, which is what every index in this system means and what the viewer navigates
            # by; this is the number the reader sees on the page. They differ by however much front
            # matter the report has, which is why showing only one of them misleads.
            "printed": p.get("printed_page"),
            "statement": p.get("statement"),
            "entity": p.get("scope"),
            "scope_reason": reason,
            "scope_conflict": conflict,
            "parts": classifier_parts(p),
            "overridden": idx in overridden,
        })
    paged = fmt in (None, "pdf")
    sections, per = build_sections(pages, scope, sections_off) if paged else ([], {})
    for card in cards:
        card.update(per.get(card["no"] - 1, {"reads": [], "unread": None}) if paged
                    else {"reads": None, "unread": None})
    # Counted from the cards, by the same helper the sample route uses — see app/services/
    # page_scope.py for why the two routes are no longer allowed their own arithmetic.
    return {"pages": cards, **scope_counts(cards),
            "format": fmt, "sections": sections,
            "read": sum(1 for c in cards if c["reads"]) if paged else None,
            "last_run": last_run,
            "locked": bool(last_run and last_run.get("status") == "running")}


def _last_run_info(session: Session, row) -> dict | None:
    """The document's latest run as Page Scope needs it, or None before the first one.

    COLUMNS, NOT THE ROW: the Workspace's source viewer reads /pages too, and a run's `result`
    carries the whole spread. `run_number` is the run's place in the document's history, counted
    here: the column of that name is not written when a run starts, so every run stores 1."""
    from app.db.models import ExtractionRun
    from app.services.page_sections import reads_current_pages

    hit = session.execute(
        select(ExtractionRun.id, ExtractionRun.status, ExtractionRun.created_at,
               ExtractionRun.options)
        .where(ExtractionRun.document_id == row.id)
        .order_by(ExtractionRun.created_at.desc()).limit(1)).first()
    if hit is None:
        return None
    count = session.execute(
        select(func.count()).select_from(ExtractionRun)
        .where(ExtractionRun.document_id == row.id)).scalar_one()
    return {"run_id": hit.id, "run_number": count, "status": hit.status,
            "created_at": hit.created_at.isoformat() if hit.created_at else None,
            "reads_current_pages": reads_current_pages(hit.options, row)}


def _pages_payload(session: Session, row, pages: list[dict]) -> dict:
    """The /pages answer for a document row — what GET serves and every page edit returns, so the
    screen replaces its copy with the server's rather than patching one card (an edit of one page
    can change how the next one is read)."""
    last_run = _last_run_info(session, row)
    return _build_pages(pages, row.page_scope, row.page_overrides, fmt=row.fmt,
                        sections_off=row.sections_off, last_run=last_run,
                        reader=_reader_scope(session, last_run))


def _reader_scope(session: Session, last_run: dict | None) -> dict[int, dict]:
    """The latest run's own record of why each face page's figures took their entity, by page
    index — only for a run that finished and read the pages as they now are, since another reading
    may have decided otherwise. The run's PAGES only (a JSON path), not its result: that carries the
    whole spread."""
    from app.db.models import ExtractionRun

    if not last_run or last_run.get("status") != "succeeded" or not last_run.get(
            "reads_current_pages"):
        return {}
    pages = session.execute(select(ExtractionRun.result["pages"])
                            .where(ExtractionRun.id == last_run["run_id"])).scalar_one_or_none()
    out: dict[int, dict] = {}
    for p in pages if isinstance(pages, list) else ():
        ev = (p or {}).get("evidence") if isinstance(p, dict) else None
        if isinstance(ev, dict) and ("reader_scope" in ev):
            out[int(p.get("index", 0) or 0)] = {k: ev.get(k) for k in
                                                ("scope_reason", "scope_conflict", "reader_scope")}
    return out


def _refuse_while_running(session: Session, row) -> None:
    """A run in flight read the pages as they were when it started; a change now would describe
    neither that run nor the next one, so it waits. 409, naming the run."""
    info = _last_run_info(session, row)
    if info and info["status"] == "running":
        raise HTTPException(status_code=409, detail={
            "error": "run_in_flight",
            "message": "A run is extracting this document. Wait for it to finish before "
                       "changing which pages are read.",
            "run_id": info["run_id"]})


def _document_pages(row, store: LocalObjectStore) -> list[dict]:
    """The document's classified pages — the copy persisted at upload, recomputing (and
    back-filling) only for legacy rows that predate page persistence."""
    if row.pages:
        return row.pages
    doc_model, _ctx = analyze_document(store.get(row.object_key), filename=row.filename or "")
    return [p.model_dump(mode="json") for p in doc_model.pages]


@router.get("/{document_id}/pages", dependencies=[Depends(authorized_document)])
def get_document_pages(
    document_id: str,
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
) -> dict:
    """Real per-page classification for the Page Scope screen. Served from the pages captured
    at upload (no recompute), with inclusion reflecting any persisted user scope, what each page
    is read for, and whether the latest run read the pages as they now are."""
    from app.db.models import Document

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _pages_payload(session, row, _document_pages(row, store))


class PageOverridesEdit(BaseModel):
    # One entry per page: {"page": <0-based index>, "parts": [{from_y, kind, statement, entity}]}.
    # The whole set: a page left out loses its override; a page with no parts likewise.
    overrides: list[dict]


@router.put("/{document_id}/page-overrides",
            dependencies=[Depends(require(Permission.PIPELINE_RUN)), Depends(authorized_document)])
def set_page_overrides(
    document_id: str,
    body: PageOverridesEdit,
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
) -> dict:
    """Save a person's correction of how pages are read — which parts of a page are a statement
    face (and which statement, whose figures), notes, or not read — for every later run of this
    document. An invalid entry is a 422 naming the page and the part. A page given a face or notes
    part is added to a persisted page scope, so the correction is not silently out of scope; a
    page scope the reader ignores (it holds no page that is read) is dropped instead. Refused with
    a 409 while a run is extracting the document."""
    from app.db.models import Document
    from app.services.page_overrides import OverrideError, normalise
    from app.services.page_sections import selection_after_correction

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    _refuse_while_running(session, row)
    pages = _document_pages(row, store)
    try:
        cleaned = normalise(body.overrides, page_count=len(pages))
    except OverrideError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if row.page_scope is not None:
        row.page_scope = selection_after_correction(pages, row.page_overrides, cleaned,
                                                    row.page_scope)
    row.page_overrides = cleaned or None
    if row.pages is None:
        row.pages = pages
    session.commit()
    return {"ok": True, "document_id": document_id, "overrides": cleaned,
            **_pages_payload(session, row, pages)}


class ScopeEdit(BaseModel):
    included_pages: list[int]


@router.put("/{document_id}/scope",
            dependencies=[Depends(require(Permission.PIPELINE_RUN)), Depends(authorized_document)])
def set_document_scope(
    document_id: str,
    body: ScopeEdit,
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
) -> dict:
    """Persist the user's page selection for extraction. Extraction then restricts itself to
    these pages. Indices are validated against the document's pages; an empty selection resets to
    the default (all face/notes pages). Refused with a 409 while a run is extracting the document.

    The Page Scope screen no longer edits the selection page by page — it changes what a page is
    read for (PUT /sections) — and this route stays for callers that set a selection directly."""
    from app.db.models import Document

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    _refuse_while_running(session, row)
    pages = _document_pages(row, store)
    valid = {(p.get("index", 0) or 0) for p in pages}
    chosen = sorted({i for i in body.included_pages if i in valid})
    # Empty (or a selection matching the default) → clear the override so the default applies.
    row.page_scope = chosen or None
    if row.pages is None:
        row.pages = pages          # back-fill persistence for legacy rows
    session.commit()
    return {"ok": True, "document_id": document_id,
            "included_pages": chosen, "count": len(chosen),
            **_pages_payload(session, row, pages)}


class SectionItem(BaseModel):
    # Every page number here is 1-based: the sheet number under each page on the screen.
    id: Literal["balance_sheet", "profit_and_loss", "cash_flow", "changes_in_equity", "notes"]
    on: bool | None = None
    add: list[int] | None = None
    remove: list[int] | None = None
    # The section's pages typed out ("6, 9–10"), or listed.
    pages: str | list[int] | None = None


class SectionsEdit(BaseModel):
    sections: list[SectionItem]


@router.put("/{document_id}/sections",
            dependencies=[Depends(require(Permission.PIPELINE_RUN)), Depends(authorized_document)])
def set_document_sections(
    document_id: str,
    body: SectionsEdit,
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
) -> dict:
    """Change which pages a section — a statement, or the notes — is read from, or switch a
    section off (Page Scope). One click on the screen is one call.

    The section's pages are not stored: the edit is turned into the two things a document already
    carries, its page corrections (a page added to a section is read as one part for it; a page
    removed from it has that part not read) and its page selection, plus the sections switched off.
    Answers with the whole /pages payload, and `kept`: typed pages left as they were because they
    are read for another section or cut into parts. Nothing is written on a refusal: 409 for a
    document that is not a PDF or while a run is extracting it, 422 for pages that cannot be read
    or a page cut into parts that one click cannot change."""
    from app.db.models import Document
    from app.services.page_overrides import OverrideError
    from app.services.page_sections import SectionEditError, apply_edit

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if row.fmt != "pdf":
        raise HTTPException(status_code=409, detail={
            "error": "not_paged", "format": row.fmt,
            "message": "Page scope applies to PDF documents; this one is not a PDF."})
    _refuse_while_running(session, row)
    pages = _document_pages(row, store)
    try:
        overrides, scope, off, kept = apply_edit(
            pages, row.page_overrides, row.page_scope, row.sections_off,
            [item.model_dump() for item in body.sections], page_count=len(pages))
    except SectionEditError as exc:
        raise HTTPException(status_code=422, detail={"error": exc.code, "message": exc.message,
                                                     **exc.params}) from exc
    except OverrideError as exc:
        raise HTTPException(status_code=422, detail={"error": "invalid_override",
                                                     "message": str(exc)}) from exc
    row.page_overrides, row.page_scope, row.sections_off = overrides, scope, off
    if row.pages is None:
        row.pages = pages          # back-fill persistence for legacy rows
    session.commit()
    return {**_pages_payload(session, row, pages), "kept": kept}


# Fallback chrome for the reference statement types. The real label + canonical-key prefix
# are derived from the run's template (see _stmt_label/_stmt_prefix), so a template that adds
# a fourth statement (e.g. changes in equity) renders without code changes; these maps only
# apply when the template omits a label or can't be resolved.
_STMT_PREFIX = {"balance_sheet": "bs", "profit_and_loss": "pl", "cash_flow": "cf"}
_STMT_LABEL = {"balance_sheet": "Balance sheet", "profit_and_loss": "Profit & loss",
               "cash_flow": "Cash flow"}


def _stmt_node(template_def: dict | None, statement_type: str) -> dict | None:
    return next((s for s in (template_def or {}).get("statements", [])
                 if s.get("type") == statement_type), None)


# Why a statement is serving no rows, keyed by the code the payload publishes so the code and the
# sentence cannot drift apart.
_STATEMENT_REFUSALS = {
    "statement_not_in_template":
        "This run's template declares no statement of this type, so none is shown. Extracted "
        "figures that reach no statement are reported in the review queue; re-extract against a "
        "template that declares it to see it here.",
    "template_declares_no_lines":
        "This run's template declares this statement but no line items under it, so there is "
        "nothing to render. Fix the template and re-extract; the figures themselves are unaffected.",
    "basis_not_extracted":
        "No figures were extracted for this statement on this basis. Check the page scope, or the "
        "other basis.",
}


def _statement_refusal(reason: str, locale: str) -> dict:
    """Why a statement is serving no rows, as a machine-readable code and the reader's sentence.

    THE EMPTY GRID IS NOT SELF-EXPLANATORY, and it has two causes that need telling apart: the run's
    template declares no statement of this type at all, or it declares one and nothing was extracted
    for the requested basis. "Nothing here" reads as "the extraction found nothing", which sends an
    analyst back to the document after figures that were never going to be shown.

    ``viewer.callout`` carries the same sentence and is NOT a second spelling of it: the callout is
    defined as the one line of prose a spread prints about itself, and when the spread is refused the
    refusal is that line. This block exists because only one of the Workspace's three viewer branches
    renders the callout — the paper preview, which a real uploaded PDF or workbook never takes — so a
    client showing the grid area has to be able to read the reason where the rows would have been.

    An unrecognised reason is a ``KeyError`` rather than a blank message: a refusal that cannot say
    why is the very state this exists to remove.
    """
    return {"reason": reason, "message": _t(_STATEMENT_REFUSALS[reason], locale)}


def _template_skeleton(stmt: dict | None) -> list[tuple[str, dict]]:
    """One statement's skeleton as the grid lays it out: ``("section", node)`` headings and
    ``("line", node)`` figure rows, in template order.

    A section with keyed children is a HEADING followed by those children. A section with none is
    itself a single figure row — that is how the template declares a statement-level total (gross
    profit, profit before tax, total assets, net assets, closing cash), and skipping those left a
    P&L with no "Profit for the year" on it.

    ONE walk, because the grid and the review queue ask the same question from opposite ends: the
    grid emits these keys and nothing else, and the queue raises a finding for every mapped row
    whose key is not among them. Two walks would let a key count as declared for one and undeclared
    for the other — the grid dropping a figure the queue never reported, which is precisely the
    silent disappearance this layer exists to prevent.
    """
    out: list[tuple[str, dict]] = []
    for sec in (stmt or {}).get("sections") or []:
        children = [c for c in sec.get("children") or [] if c.get("canonical_key")]
        if not children:
            if sec.get("canonical_key"):
                out.append(("line", sec))
            continue
        out.append(("section", sec))
        out.extend(("line", c) for c in children)
    return out


# Statement types served as a MATRIX — component columns, movement rows — rather than as the
# template's skeleton. ONE list, because three places turn on the same fact and any disagreement
# between them loses a figure: `_build_statement` dispatches these to `_build_matrix_statement`,
# `_declared_line_keys` must not count their template lines as grid keys (the matrix renders none of
# them), and `_rows_on_a_matrix_face` exempts the rows the matrix does show.
_MATRIX_STATEMENTS = ("changes_in_equity",)


def _rows_on_a_matrix_face(rows: list[dict], template_def: dict | None) -> set[int]:
    """Positions of rows that a MATRIX statement shows, when the template declares one.

    The off-template finding says a mapped row "appears on no spread", and for these rows that would
    be false: a matrix renders its movements as printed, so a movement whose concept the template
    puts on no LINE still reaches a face. Left out, one payload would render a row on the equity
    matrix and simultaneously report it as reaching nothing — the self-contradiction the shared
    ``_template_skeleton`` walk exists to prevent, arriving by the one door that walk cannot cover,
    because a matrix has no skeleton to walk.

    Identity rather than equality: two movements can print the same caption and the same figures, and
    ``_matrix_rows`` hands back the very dicts it filtered out of ``rows``.
    """
    if not any(_stmt_node(template_def, t) for t in _MATRIX_STATEMENTS):
        return set()
    shown = {id(r) for basis in ("consolidated", "standalone")
             for r, _cells in _matrix_rows(rows, basis)}
    return {i for i, r in enumerate(rows) if id(r) in shown}


def _declared_line_keys(template_def: dict | None) -> set[str]:
    """Every canonical key this template puts on a statement GRID, across all of its statements.

    Deliberately NOT ``_remap_targets``: that list excludes calculated subtotals and headers because
    a printed figure must not be written ONTO them, which is a different question from whether the
    template declares the line at all. A row mapped to ``bs_total_assets`` does reach the grid, so it
    is not off-template — treating it as one would raise a finding against a row the reader can see.

    And deliberately NOT every declared node either: a matrix statement's lines are skipped, because
    ``_build_matrix_statement`` renders movement rows and never consults the skeleton. Counting them
    made a row mapped to a declared equity line reach no face and raise no finding at once — declared
    enough to be silent, rendered nowhere.
    """
    return {node["canonical_key"]
            for stmt in (template_def or {}).get("statements", [])
            if stmt.get("type") not in _MATRIX_STATEMENTS
            for kind, node in _template_skeleton(stmt) if kind == "line"}


def _stmt_prefix(template_def: dict | None, statement_type: str) -> str:
    """The canonical-key prefix for a statement (e.g. 'bs'), read from the template's own
    keys so it isn't limited to the three reference statements."""
    node = _stmt_node(template_def, statement_type)
    if node:
        for sec in node.get("sections", []):
            for c in sec.get("children") or []:
                k = c.get("canonical_key") or ""
                if "_" in k:
                    return k.split("_", 1)[0]
    if statement_type in _STMT_PREFIX:
        return _STMT_PREFIX[statement_type]
    return statement_type.split("_", 1)[0] if statement_type else ""


def _stmt_label(template_def: dict | None, statement_type: str, locale: str) -> str:
    """The statement's display label in the output locale — from the template node's
    label_i18n/label, falling back to the reference labels then a humanized type."""
    node = _stmt_node(template_def, statement_type)
    if node:
        lbl = (node.get("label_i18n") or {}).get(locale) or node.get("label")
        if lbl:
            return lbl
    if statement_type in _STMT_LABEL:
        return _t(_STMT_LABEL[statement_type], locale)
    return statement_type.replace("_", " ").title()


def _to_num(v):
    if v is None:
        return None
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def _basis_values(r: dict, basis: str) -> list[dict]:
    """Values for the requested basis; values with no basis are treated as consolidated."""
    return _basis_values_of(r, basis)


def _cur_prior(r: dict, basis: str = "consolidated") -> tuple[dict | None, dict | None]:
    """This row's current- and prior-period values. A period the row has no figure for stays
    None — see services.periods for why the positional fallback must not fire here."""
    return split_current_prior(_basis_values(r, basis))


def _inspector(r: dict, cur: dict | None) -> dict:
    prov = (cur or {}).get("provenance")
    # A figure the pipeline INFERRED must not read as one it matched. The row carrying a subtotal's
    # sole component (stages.map_line_items) has method "rule", so "Mapped by rule" would tell the
    # analyst a caption on the page said "Current tax" when no such caption exists — the figure is
    # the total, filed here because nothing evidenced a sibling. Say that instead.
    flags = ((cur or {}).get("confidence") or {}).get("flags") or []
    inferred = next((f.split(":", 1)[1] for f in flags
                     if f.startswith("inferred_sole_component:")), "")
    return {"tag": "inferred" if inferred else "machine",
            "src": _prov_label(prov) if prov else "",
            "formula": "", "result": str((cur or {}).get("value") or ""),
            "note": (f"Inferred: the face printed {inferred} alone and no sibling component was "
                     "evidenced on the face or in its note"
                     if inferred else f"Mapped by {r.get('mapping_method') or 'ensemble'}")}


def _run_rulebook(session: Session, run) -> tuple[object | None, str]:
    """``(the MATCHER'S WORKING VIEW of the configuration this run used, why there is none)``.

    The configuration is the pinned ``LineItemVersion`` — the one place configuration lives — and
    the view is built the way the mapper builds it, ``build_working_view(load_line_item_set(...))``,
    so a re-map reads exactly the concepts and sections the run was mapped against. There is no
    ontology row to select here any more; the projection is the only route to a working view.

    Resolved, because the section layer the set authors once per section only reaches a concept
    through the fold — and the section is exactly what a re-map has to read.

    THE REASON IS THE POINT. A stored version can fail to load, and it is not hypothetical: this
    repository's own database carried 30 of 33 stored runs — 18 of them succeeded — pinning a
    configuration that raised 358 validation errors when read back. Both callers below must keep
    going when that happens (a re-map and a statement are not worth failing over a stored
    configuration that will not load), but "keep going" used to mean answering None and [] with
    nothing said anywhere, so a reviewer's re-map came back tagged section None under Others and the
    screen offered no reason. The reason travels with the answer instead.

    Two distinct absences, because they are not the same news: a run that named no configuration is
    ordinary (the pin is nullable, and a run recorded before it existed has no answer), a
    configuration that will not load is a defect.
    """
    from app.db.models import LineItemVersion
    from app.schemas.line_items import load_line_item_set
    from app.services.working_view import build_working_view

    lid = _run_line_item_version_id(run)
    row = session.get(LineItemVersion, lid) if lid else None
    if row is None:
        return None, "no_rulebook" if not lid else "rulebook_missing"
    try:
        return build_working_view(load_line_item_set(row.definition)), ""
    except Exception as exc:  # noqa: BLE001 — a malformed configuration must not break a re-map
        return None, f"rulebook_unloadable: {type(exc).__name__}"


def _line_item_set_for_run(session: Session, run):
    """The FULL configured line-item set this run used, or None.

    NOT `_line_item_view_for_run`, and the difference is the reason this exists.
    `services.working_view.build_working_view` projects the MATCHABLE concepts and drops all 77
    sub-line items, which is right for a matcher and exactly wrong for the Line Items sheet: the
    sub-lines are what that sheet is for. So this returns the loaded set itself.
    """
    from app.db.models import LineItemVersion
    from app.schemas.line_items import load_line_item_set

    lid = _run_line_item_version_id(run)
    row = session.get(LineItemVersion, lid) if lid else None
    if row is None:
        return None
    try:
        return load_line_item_set(row.definition, resolve=True)
    except Exception:  # noqa: BLE001 — a malformed set must not fail the whole export
        return None


def _line_item_view_for_run(session: Session, run):
    """The working view of the configuration this run was launched against, or None when it named
    none.

    The reason-bearing form is :func:`_run_rulebook`; use that where the caller can report it.
    """
    return _run_rulebook(session, run)[0]


def _netting_rules_for_run(session: Session, run) -> list:
    """The face-line netting rules from the LINE-ITEM SET the run used (empty when none/unavailable).

    Empty stays the answer when the configuration will not load, and here that is not a degradation:
    the shipped set declares ``netting_rules: 0``, as did all three of the versions the 30 pinning
    runs named, so [] is what a loadable configuration would have said too. It is logged rather than
    reported because this feeds an opportunistic cache (``extractions._maybe_cache_netting``) with
    no response to put it on.
    """
    ont, why = _run_rulebook(session, run)
    if ont is None:
        if why.startswith("rulebook_unloadable"):
            logger.warning("netting rules unavailable for run %s: %s", getattr(run, "id", ""), why)
        return []
    return ont.netting_rules


def _template_for_run(session: Session, run) -> dict | None:
    """The template THIS RUN was launched against, or None. There is no fallback.

    The id comes from ``_run_template_id`` so this and the coverage band cannot disagree about
    whether a template was attached at all.

    It used to fall back to the newest seeded ``TemplateVersion`` when the run named none, and the
    template is genuinely optional (``ExtractionOptions.template_version_id`` defaults to None and
    the upload screen allows it). So a run extracted with only a line-item set served a coverage band
    reading {"available": false, "reason": "no_template"} directly above four
    TEMPLATE-DERIVED findings — two calculated_mismatch and two uncomputed, built from some other
    template's rollup children and node labels. That is the same self-contradiction inside one
    payload that ``_run_template_id`` was introduced to close, reached by the other half of the
    question: agreeing on how to READ the id is worth nothing while one reader answers "none" and
    the other substitutes a template the analyst never chose.

    Findings, labels and computed subtotals attributed to an unchosen template are worse than
    absent ones: nothing on the screen says which template they came from. Without an id the answer
    is None, and every caller already handles it — ``_calculated_checks`` returns [],
    ``_flip_sign_action`` refuses the button, the statement falls back to the extracted labels.
    """
    from app.db.models import TemplateVersion

    tid = _run_template_id(run)
    if not tid:
        return None
    tv = session.get(TemplateVersion, tid)
    return tv.definition if tv else None


def _superseded_template(session: Session, run) -> dict | None:
    """This run's PINNED template version against the newest one stored under the same key.

    Stated because a run cannot be un-pinned. ``_template_for_run`` resolves the template the run was
    launched against and there is no fallback, so a document extracted before a template revision
    goes on rendering the old shape for as long as that run is the latest one — which is exactly how
    a corrected line order still looks wrong on screen, and how a reader comparing two documents can
    be reading two different spreads without anything saying so. The two are indistinguishable
    otherwise: nothing else in the payload names the template's version.

    STATED, NOT ACTED ON. Re-extracting is a new run against the current template, and it discards
    every manual value, comment and re-map recorded on this one — a decision for the analyst, not a
    side effect of opening a statement. ``POST /documents/{id}/extractions`` already starts that run.

    ``latest_version`` is the highest version STORED for the key, not the highest ``is_published``
    one: ``routes/templates.py::_publish`` writes each new version with ``is_published`` defaulting
    to False and nothing ever flips it, so filtering on that flag would report a genuinely superseded
    run as current. The flag is written by ONE place, ``sample/reference.py``, which publishes each
    shipped template as the newest version and clears the flag off the prior ones — so it marks the
    seeded row of each shipped key, not "the only published row in the table" as this used to say:
    the repo ships two reference templates, and a database that has not been reseeded since the
    clearing loop reached the extra pair can hold the flag on many rows of one key besides.

    None when the run named no template (nothing to be superseded) or when the pinned row is gone.
    """
    from sqlalchemy import func

    from app.db.models import TemplateVersion

    tid = _run_template_id(run)
    tv = session.get(TemplateVersion, tid) if tid else None
    if tv is None:
        return None
    latest = session.execute(
        select(func.max(TemplateVersion.version))
        .where(TemplateVersion.template_key == tv.template_key)
    ).scalar() or tv.version
    return {"superseded": int(latest) > int(tv.version), "run_version": int(tv.version),
            "latest_version": int(latest), "template_key": tv.template_key}


_BASIS_LABEL_I18N = {
    "consolidated": {"en": "Consolidated", "zh": "合并", "ar": "موحّد", "fr": "Consolidé"},
    "standalone": {"en": "Standalone", "zh": "单独", "ar": "مستقل", "fr": "Individuel"},
}


def _loc(node: dict, locale: str) -> str:
    """A template node's label in the output locale, from label_i18n (falls back to label)."""
    return (node.get("label_i18n") or {}).get(locale) or node.get("label") or ""


def _disp_period(lbl: str | None, idx: int, locale: str) -> str:
    """Display a period header: the source's own header (e.g. a year-end date like
    '31 Mar 2025') when it captured one; otherwise the generic Current/Prior label."""
    if not lbl or lbl in ("current",) or lbl.startswith("col"):
        return _t("Current" if idx == 0 else "Prior", locale)
    if lbl == "prior":
        return _t("Prior", locale)
    return lbl


def _period_labels(rows: list[dict], basis: str, locale: str) -> list[str]:
    """The two period-column headers for one basis of a statement's rows."""
    # A generator, so the early `break` inside still stops before touching every row.
    return _period_labels_from((_basis_values(r, basis) for r in rows), locale)


def _period_labels_from(value_lists: Iterable[list[dict]], locale: str) -> list[str]:
    """The two period-column headers, from the value lists whose figures sit under them. Uses the
    real headers the extractor captured (Excel carries the year/date text); falls back to
    Current/Prior (e.g. native PDF, where the column header date isn't yet detected).

    Taking the VALUE LISTS rather than rows-plus-basis is what lets the note-detail route reuse
    this: a note row's values are the same shape, and the header a note table prints above its
    figures has to be derived from those very figures. Two labellers would let the Notes screen
    and the Workspace label the same figures differently, which is exactly what "FY25"/"FY24"
    hardcoded above a 2023/2022 filing did.

    Each header is looked up by the period it NAMES, across every list, rather than taken
    positionally from the first one that carries any value at all — a row printed for one year
    only would otherwise label both columns with that year's period.
    """
    found: dict[str, str | None] = {}
    positional: list[str | None] | None = None
    for vals in value_lists:
        if not vals:
            continue
        displays = period_displays(vals)
        for period, disp in displays.items():
            # If the same printed value appears in both slots (e.g. both columns read as
            # "At 1 August 2023"), keep the slot identity rather than collapsing to a single
            # shared label. The screen is then free to render Current/Prior instead of the
            # duplicated period caption, which is the only honest label available.
            if period in ("current", "prior"):
                found.setdefault(period, disp)
        if positional is None and not displays:
            # A row whose columns are unnamed (col0/col1) still tells us the header order.
            positional = [(v.get("period_display") or v.get("period_label")) for v in vals]
        if "current" in found and "prior" in found:
            break
    if found:
        current_disp = found.get("current")
        prior_disp = found.get("prior")
        if current_disp == prior_disp and current_disp is not None:
            return [_t("Current", locale), _t("Prior", locale)]
        return [_disp_period(current_disp, 0, locale),
                _disp_period(prior_disp, 1, locale)]
    if positional:
        return [_disp_period(positional[0] if positional else None, 0, locale),
                _disp_period(positional[1] if len(positional) > 1 else None, 1, locale)]
    return [_t("Current", locale), _t("Prior", locale)]


# A two-column comparative labels its values positionally — "current", "prior", "col2" for a
# third numeric column. A matrix labels them with the column header text it read off the page
# ("Issued capital", "Retained profits"). That is the discriminator between the two shapes, and
# it needs no extra plumbing: the label already travels with every value.
_POSITIONAL_PERIOD = re.compile(r"^(current|prior|col\d+)$", re.IGNORECASE)
# A column header that reads as a period rather than a component. Excel carries the sheet's real
# header TEXT in period_label ("2023", "31 December 2023", "FY2024"), so without this every
# spreadsheet row looks like an equity movement with two component columns.
_PERIOD_LIKE = re.compile(r"(19|20)\d{2}|\bfy\b|\bq[1-4]\b|年", re.IGNORECASE)


def _is_named_column(label) -> bool:
    """Whether a value's column is NAMED — an equity component ("Retained profits") — as opposed
    to a period, whether that period was labelled positionally or by its own printed date.

    Delegates to services.periods so the Excel reader (which decides how to LABEL a column) and
    the statement builder (which decides how to READ one) cannot disagree.
    """
    return names_a_component(label)


def _matrix_cells(row: dict, basis: str) -> dict[str, object]:
    """This row's named component cells for one basis — empty for a comparative row."""
    out: dict[str, object] = {}
    for v in row.get("values") or []:
        if (v.get("basis") or "consolidated") != basis:
            continue
        if _is_named_column(v.get("period_label")):
            out[str(v["period_label"])] = v
    return out


def _matrix_rows(rows: list[dict], basis: str) -> list[tuple[dict, dict]]:
    """(row, named cells) for every row that is part of the matrix.

    A movement in equity always touches at least its own component and a total column, so two
    named cells is the floor — that keeps a stray one-column row out of the statement.
    """
    out = []
    for r in rows:
        cells = _matrix_cells(r, basis)
        if len(cells) >= 2:
            out.append((r, cells))
    return out


def _matrix_columns(rows: list[dict], basis: str) -> list[str]:
    """The component columns of a matrix statement, in the order they are PRINTED.

    Column identity is the header text extraction already attached to each value; the order is the
    ``column_index`` extraction recorded with it, because a dict of values has no left-to-right
    order of its own and equity statements are read left-to-right — issued capital through to total
    equity.

    The fallback is the page geometry (the median x of a column's cells), which is what every
    column carried before the index was persisted, and is still right for a source with no page
    axis at all — an Excel sheet, where each cell's box is null and the encounter order stands. It
    is used only when NO column carries an index: mixing the two scales would order some columns by
    position and the rest by pixels, which is not an order.
    """
    idx: dict[str, list[float]] = {}
    xs: dict[str, list[float]] = {}
    for _r, cells in _matrix_rows(rows, basis):
        for name, v in cells.items():
            ci = v.get("column_index")
            if ci is not None:
                idx.setdefault(name, []).append(float(ci))
            box = ((v.get("provenance") or {}).get("bbox")) or {}
            x = box.get("x0")
            xs.setdefault(name, []).append(0.0 if x is None else float(x))
    def median(vals: list[float]) -> float:
        vals = sorted(vals)
        return vals[len(vals) // 2] if vals else 0.0
    if len(idx) == len(xs):            # every column reported where it was printed
        return sorted(idx, key=lambda name: median(idx[name]))
    return sorted(xs, key=lambda name: median(xs[name]))


def _build_matrix_statement(rows: list[dict], statement_type: str, filename: str, *,
                            basis: str, locale: str, units_ctx: dict | None,
                            company: str | None, doc_format: str, page_count: int,
                            template_def: dict | None) -> dict:
    """A matrix statement: named component columns, one row per movement, in document order.

    Rows keep the caption as printed. A movement's identity in a statement of changes in equity
    IS its caption ("Profit for the year", "Dividends paid", "Acquisition of a subsidiary"), and
    there is no section skeleton to slot it into — so the printed order is the statement's order,
    and every parsed row appears. ``cells`` is keyed by column name; ``v1``/``v2`` stay null so
    nothing downstream mistakes a component for a period.

    THE STATEMENT IS THE UNIT OF THE TEMPLATE'S PERMISSION HERE, not the row. Everywhere else "no
    line the template does not define may reach a statement" is decided per line, because a
    comparative's rows ARE template line items. A matrix's rows are movements through the year, and
    the template declares no movements — so filtering row by row would have to invent a
    correspondence between "Acquisition of a subsidiary" and some template line that the template
    never states, and would delete the statement's real content on the strength of that invention.
    The one thing the template can honestly declare about a matrix is whether it carries the
    statement at all. So: declared, and every parsed movement shows as printed; not declared, and
    the statement is refused outright rather than rendering a face nothing asked for.

    Refused loudly and with nothing lost. The tab is out of the nav but the route, this builder and
    the ``StatementKey`` are all live, so a deep link still arrives here — it now arrives at an empty
    grid carrying ``refused``, which says why in a code and a sentence, instead of at rows no template
    declares. A movement row that mapped to no concept is already an ``unmapped`` finding in the
    review queue, with the re-map offer that resolves it, so refusing the face hides no figure.
    """
    declared = template_def is None or _stmt_node(template_def, statement_type) is not None
    columns = _matrix_columns(rows, basis) if declared else []
    out: list[dict] = []
    for r, raw_cells in (_matrix_rows(rows, basis) if declared else []):
        cells = {name: _to_num(v.get("value")) for name, v in raw_cells.items()}
        prov = next((v.get("provenance") for v in raw_cells.values() if v.get("provenance")), None)
        cat, pct = _conf_cat(r.get("mapping_confidence"))
        label = r.get("source_label") or ""
        out.append({
            "id": r.get("canonical_key") or f"eq:{len(out)}:{label[:40]}",
            "label": label, "source_label": label,
            # A row whose every figure lands in a "total" column is the statement's own subtotal.
            "kind": "subtotal" if _looks_like_equity_total(label) else "item",
            "note": r.get("note"), "note2": None, "status": None,
            "confidence": {"cat": cat, "pct": pct} if r.get("mapping_confidence") else None,
            "editable": False, "formula": None,
            "inspector": _inspector(r, {"value": next(iter(cells.values()), None),
                                        "provenance": prov}),
            "contributions": None, "cells": cells,
            # A matrix has no prior COLUMN — its columns are components — so there is no second
            # period provenance to carry.
            "v1": None, "v2": None, "source": prov, "source2": None,
        })

    # Why the matrix is empty, when it is — the same two-cause answer the comparative grid gives, for
    # the same reason: a blank grid reads as "the extraction found nothing" and sends the analyst
    # after movements that were never going to be shown. A declared statement with nothing
    # matrix-shaped on this basis is a filing/scope question, not a template one.
    refused = None if declared and out else _statement_refusal(
        "statement_not_in_template" if not declared else "basis_not_extracted", locale)
    basis_label = _t("Consolidated" if basis == "consolidated" else "Standalone", locale)
    return {
        "statement": statement_type,
        "label": _stmt_label(template_def, statement_type, locale),
        "basis": basis,
        # The shape the client must render. Absent/"comparative" is the two-column default.
        "layout": "matrix",
        "columns": [{"key": c, "label": c} for c in columns],
        "periods": [],
        "currency": (units_ctx or {}).get("currency") or "",
        "currency_symbol": "", "units": (units_ctx or {}).get("units_label") or "",
        "units_scale_factor": _to_num((units_ctx or {}).get("scale_factor")) or 1.0,
        "format": doc_format, "page_count": page_count,
        "rows": out,
        # Null when the statement is being served. See `_statement_refusal`.
        "refused": refused,
        "viewer": {
            "company": company or filename, "subtitle": _t("Extracted statement", locale),
            "chips": [{"label": basis_label, "active": True}],
            "callout": _t("Columns are equity components as printed, not periods. Click a row "
                          "to see it in the document.", locale) if refused is None
                       else refused["message"],
        },
    }


# A movement row whose caption is an opening/closing balance is the matrix's own subtotal line.
_EQUITY_TOTAL = re.compile(
    r"^\s*(at|as at|balance(s)? (at|as at))\b|^\s*(於|于|截至)", re.IGNORECASE)


def _looks_like_equity_total(label: str) -> bool:
    return bool(_EQUITY_TOTAL.search(label or ""))


def _equity_closing(rows: list[dict], basis: str) -> tuple[str, float, str] | None:
    """The equity statement's CLOSING total equity, as (caption, amount, name of the line).

    The last balance line in document order is the closing one — an equity statement runs
    opening balance, movements, closing balance, and a two-year statement simply does that
    twice. Returns None when the document carries no equity matrix at all.

    The third element is how the review queue NAMES the line this row is: its canonical_key when the
    matrix row mapped to one, else the caption as printed. It is returned rather than re-derived by
    the caller because this function is the only place that knows WHICH row was taken as the closing
    one — and the equity_tie card indicts it, so the header tile counting "lines with no finding" has
    to be able to exclude it. `_matrix_rows` FILTERS `rows`, so this row is one of them; the card
    used to assert otherwise and named only the balance sheet's total.
    """
    total_col = None
    last = None
    for r, cells in _matrix_rows(rows, basis):
        if total_col is None:
            total_col = next((c for c in cells if "total equity" in c.lower()), None)
        if total_col and _looks_like_equity_total(r.get("source_label") or ""):
            v = _to_num((cells.get(total_col) or {}).get("value"))
            if v is not None:
                last = (r.get("source_label") or "", v,
                        str(r.get("canonical_key") or r.get("source_label") or ""))
    return last


# A computed subtotal and the printed one are read from the same page in the same units, so any
# real difference is a whole currency unit or more. Below that it is float noise from the sum.
#
# THE FALLBACK, not the rule. `cross_check_master` on the configuration in force decides which
# printed subtotals are compared and how tightly; this is what applies when a caller has no
# configuration to read — a review built from a run that named none, and the tests that call these
# builders directly. Keeping the old value here is what makes the master a DECLARATION of current
# behaviour rather than a change to it.
_CALC_TOLERANCE = 0.5


class _CrossCheck:
    """Which printed subtotals are compared, and how tightly — resolved once per request.

    `keys` EMPTY MEANS EVERY CALCULATED LINE, which is the behaviour before the master existed and
    what a caller with no configuration still gets. A master that marks nothing would otherwise
    silently switch every comparison off, and "nobody declared this yet" must not read as "do not
    check anything".
    """

    __slots__ = ("keys", "tolerance")

    def __init__(self, keys=(), tolerance: float = _CALC_TOLERANCE) -> None:
        self.keys = frozenset(keys or ())
        self.tolerance = float(tolerance or _CALC_TOLERANCE)

    def compares(self, key: str) -> bool:
        return not self.keys or key in self.keys

    @classmethod
    def of(cls, line_item_set) -> "_CrossCheck":
        master = getattr(line_item_set, "cross_check_master", None)
        if master is None:
            return cls()
        return cls(master.keys, master.tolerance)


def _component_value(calc: dict, owner_key: str, index: int):
    """One component's figure for the period `calc` was evaluated for.

    Read from that period's own evaluation rather than from another period's component list: a
    Calculated is evaluated for ONE period, so reusing its figures would print this year's
    components under last year's total.
    """
    own = calc.get(owner_key)
    if own is not None and index < len(own.components):
        # The figure AS IT ENTERED the total, not as the source printed it: for a magnitude
        # member those differ in sign, and a component list that does not add up to the
        # subtotal beside it is worse than no component list at all.
        return own.components[index].contribution
    return None


_CALC_NOTES = {
    "calculated": "Computed from the {n} template lines below, each of which clicks through to "
                  "the page it was printed on. The document's own printed figure is held for "
                  "review, not shown here — a subtotal that contradicts its components is a "
                  "finding rather than a number.",
    "manual": "A value entered by hand, which stands over the computed one. The components below "
              "are what the template says this line is made of.",
    # NOT "it is in the review queue", which it no longer is: a subtotal with no components is a
    # coverage fact rather than a defect, so it raises no card (`_calculated_checks`). This note and
    # the coverage band's unevaluated relation are where the reader is told, so the sentence has to
    # carry the whole of it — say only "unverified" here and nothing anywhere says why.
    "reported_uncomputed": "None of the components this line is made of were extracted, so there "
                           "was nothing to compute from and the document's printed figure is "
                           "shown unverified. Nothing disagrees with it — there was nothing to "
                           "disagree — so it raises no review item; check it against the page.",
    # Reached only when the derivation left no inputs to list; with inputs, `item_row`'s own
    # "Assembled from N note lines by the <rule> rule" note stands and this one is not built.
    "derived": "Assembled by an extraction rule from note lines rather than read off one caption. "
               "The template's own components for this line were not extracted, so the rollup "
               "could not check the figure — check it against the note it came from.",
}


def _calculated_note(origin: str, diff: float | None, n_components: int, locale: str,
                     tolerance: float = _CALC_TOLERANCE) -> str:
    note = _t(_CALC_NOTES[origin], locale).replace("{n}", str(n_components))
    if diff is not None and abs(diff) > tolerance:
        note = f"{note} {_t('The printed figure differs by', locale)} {diff:,.0f}."
    return note


def _calculated(rows: list[dict], template_def: dict | None, basis: str, period: str,
                locale: str, netted: dict[str, float] | None = None) -> dict:
    """Evaluate the template's calculated lines for one (basis, period).

    Inputs are read through ``concept_value``, so a calculated line is built from exactly the
    figures the grid shows for its components — including an analyst's manual correction to one of
    them, and any netting restatement, which is the point: whatever a component shows is what its
    subtotal is built from.

    A pass-through to ``rollups.evaluate_rows``, which the export and the KPI layer also call. The
    plumbing used to be written out again here; two spellings of "what a subtotal is" is how the
    screen and everything reading beside it come to differ.
    """
    from app.services.rollups import evaluate_rows

    return evaluate_rows(template_def, rows, basis, period, locale, netted=netted)


_KPI_CATEGORY_I18N = {
    "Liquidity": {"zh": "流动性", "ar": "السيولة", "fr": "Liquidité"},
    "Leverage": {"zh": "杠杆", "ar": "الرافعة المالية", "fr": "Endettement"},
    "Coverage": {"zh": "偿付能力", "ar": "التغطية", "fr": "Couverture"},
    "Efficiency": {"zh": "运营效率", "ar": "الكفاءة", "fr": "Efficacité"},
    "Profitability": {"zh": "盈利能力", "ar": "الربحية", "fr": "Rentabilité"},
}


def _key_provenance(rows: list[dict], basis: str) -> dict[str, tuple[dict | None, dict | None]]:
    """canonical key → (current, prior) provenance of the first line that carried it, so a
    derived figure can still be traced to the page its inputs were printed on."""
    out: dict[str, tuple[dict | None, dict | None]] = {}
    for r in rows:
        k = r.get("canonical_key")
        # Skip a row carrying nothing for THIS basis: taking the first row with the key regardless
        # left a consolidated-only line with no location on the standalone view, so the KPI inputs
        # advertised a click-through they could not deliver.
        if not k or k in out or not _basis_values(r, basis):
            continue
        cur, prior = _cur_prior(r, basis)
        out[k] = ((cur or {}).get("provenance"), (prior or {}).get("provenance"))
    return out


def _kpi_inputs_as_contributions(inputs: dict, prior_inputs: dict, provs: dict,
                                 locale: str) -> list[dict]:
    """A ratio's inputs in the same shape as a combined line's contributions, so the inspector
    shows the arithmetic with each figure clickable through to where it was printed."""
    out: list[dict] = []
    for side, sign_label in (("numerator", _t("numerator", locale)),
                             ("denominator", _t("denominator", locale))):
        # Matched by POSITION in the term list, not by resolved key: a term may name several
        # candidate keys and resolve to a different one in each period (cost of goods sold this
        # year, total operating cost last year), and keying on the current period's answer then
        # reported the prior input as absent even though the prior ratio used it.
        prior_side = list(prior_inputs.get(side) or [])
        for pos, i in enumerate(inputs.get(side) or []):
            key = str(i.get("canonical_key") or "")
            cur_prov, prior_prov = provs.get(key, (None, None))
            sign = i.get("sign") or 1
            pv = prior_side[pos].get("value") if pos < len(prior_side) else None
            out.append({
                "label": f"{sign_label}: {i.get('label') or ''}",
                "canonical_key": key or None,
                "v1": None if i.get("value") is None else sign * float(i["value"]),
                "v2": None if pv is None else sign * float(pv),
                "method": None,
                # An input the filing never reported: shown, and shown as absent.
                "residual": i.get("value") is None,
                "src": _prov_label(cur_prov), "source": cur_prov,
                "src2": _prov_label(prior_prov), "source2": prior_prov,
            })
    return out


def _build_kpi_statement(rows: list[dict], filename: str, *, basis: str, locale: str,
                         company: str | None, doc_format: str, page_count: int,
                         template_def: dict | None) -> dict:
    """The KPI view — the ratio catalog computed from THIS extraction, current beside prior.

    A ratio is not a currency amount: it carries its own unit (×, %, days) and is untouched by
    the presentation currency or magnitude an analyst picks for the statements. So every figure
    ships a formatted ``display`` string beside the raw number and the grid renders that
    verbatim, instead of scaling a current ratio of 1.35 into "thousands".

    Ratios whose inputs the filing never reported are listed as unavailable rather than dropped:
    which KPIs a document cannot support is itself a finding.
    """
    from app.services.derived import compute_ratios

    # The template's own KPI block is the catalog when it declares one — passing it is what makes a
    # declared KPI reach this view at all, and without it the block would be an inert declaration.
    cur = compute_ratios(rows, basis=basis, period="current", locale=locale,
                         template_def=template_def)
    prior = {r["key"]: r for r in compute_ratios(rows, basis=basis, period="prior", locale=locale,
                                                 template_def=template_def)}
    provs = _key_provenance(rows, basis)

    out: list[dict] = []
    seen_cat: set[str] = set()
    for ratio in cur:
        cat = ratio.get("category") or "Profitability"
        if cat not in seen_cat:
            seen_cat.add(cat)
            out.append({"id": f"kpi_sec_{cat.lower()}",
                        "label": _KPI_CATEGORY_I18N.get(cat, {}).get(locale, cat),
                        "kind": "section", "v1": None, "v2": None})
        p = prior.get(ratio["key"], {})
        contributions = _kpi_inputs_as_contributions(
            ratio.get("inputs") or {}, p.get("inputs") or {}, provs, locale)
        out.append({
            "id": f"kpi_{ratio['key']}", "label": ratio["label"], "source_label": None,
            "kind": "item", "note": None, "note2": None,
            "status": None if ratio.get("available") else "missing",
            "confidence": None,
            # Derived, not extracted: there is no single figure on a page to correct, so the fix
            # for a wrong ratio is to fix the line items it is computed from.
            "editable": False,
            "formula": ratio.get("formula"),
            "inspector": {
                "tag": _t("computed", locale) if ratio.get("available")
                       else _t("inputs not extracted", locale),
                "src": "", "formula": ratio.get("formula") or "",
                "result": ratio.get("display") or "",
                "note": _t("Computed from the extracted line items below — each one clicks "
                           "through to the page it was printed on. Correct a KPI by correcting "
                           "its inputs.", locale),
            },
            "contributions": contributions or None,
            "v1": ratio.get("value"), "v2": p.get("value"),
            # Pre-formatted with the ratio's own unit; the grid shows these instead of applying
            # the statements' currency/magnitude presentation.
            "display1": ratio.get("display") or "—", "display2": p.get("display") or "—",
            "source": None, "source2": None,
        })

    return {
        "statement": "kpi", "label": _t("KPIs", locale), "basis": basis,
        "layout": "comparative", "periods": _period_labels(rows, basis, locale),
        # Ratios are unitless: no currency, no magnitude, nothing for the presentation
        # selectors to scale. `display1`/`display2` are already in each ratio's own unit.
        "currency": "", "currency_symbol": "", "units": "", "units_scale_factor": 1.0,
        "presentation": "raw",
        "format": doc_format, "page_count": page_count,
        "rows": out,
        # Explicit rather than absent, as on the two face shapes: the KPI view serves the catalog it
        # declares whatever the filing yielded — a ratio whose inputs are missing is a row saying so
        # — so there is no state in which it refuses, and the client needs no special case for it.
        "refused": None,
        "viewer": {
            "company": company or filename, "subtitle": _t("Computed KPIs", locale),
            "chips": [{"label": _t("Consolidated" if basis == "consolidated" else "Standalone",
                                   locale), "active": True}],
            "callout": _t("Every KPI is computed from this document's own extracted figures. "
                          "Select one to see its inputs and jump to where each was printed.",
                          locale),
        },
    }


def _face_prefixes(template_def: dict | None) -> set[str]:
    """The canonical-key prefixes that DO reach a face statement, so anything else can be
    recognised as not being on one.

    A PREFIX TEST, AND NOW AN OVER-APPROXIMATION. Its one caller (services/gap_closing.py::leftovers)
    treats a row whose key carries a face prefix as already placed, which held while the grid rendered
    off-template keys under an "Other extracted items" heading. It no longer does: ``_build_statement``
    emits the template's declared lines only, so a row keyed ``bs_something_the_template_omits`` is on
    no face while this still calls its prefix a face. The consequence is bounded — gap closing offers
    one candidate fewer, and the row is raised as an ``off_template`` review finding whose re-map
    offer is the same remedy by hand — but the honest predicate is ``_declared_line_keys``, and
    ``leftovers`` should move to it.
    """
    out = {p for p in _STMT_PREFIX.values()}
    for stmt in (template_def or {}).get("statements", []):
        t = stmt.get("type")
        if t:
            p = _stmt_prefix(template_def, t)
            if p:
                out.add(p)
    return out


def _column_note_titles(note_details: list[dict]) -> dict[str, str]:
    """number -> title of the notes the NOTE column may name for a line the statement printed no
    reference beside: the notes the run read THAT PRINT A FIGURE. A note with none is a policy note
    or narrative — measured on 河钢 000709, 五、13 存货 (the inventory accounting policy) was named
    for Inventories ahead of 七、7 存货分类, the note that breaks the figure down, because its title
    is the caption exactly."""
    out: dict[str, str] = {}
    for no, d in _note_index(note_details).items():
        if any(str((v or {}).get("value") or "").strip()
               for r in (d.get("rows") or ()) for v in ((r or {}).get("values") or ())):
            out[no] = str(d.get("title") or "")
    return out


def _is_citation(trail: dict | None) -> bool:
    """Whether a trail is a model's citation of printed rows (`stages.line_item_llm`), as against a
    rule's assembly of them (note_sourced, a cascade, the alternatives rule)."""
    # …or the whole-PDF route's (`stages.whole_pdf`): the model read the figure off the file and
    # named the printed row, which is the same claim, made against the page rather than a row
    # the rules rebuilt.
    return isinstance(trail, dict) and str(trail.get("method") or "").startswith(
        ("line_item_llm:", "whole_pdf:"))


def _reads_one_printed_figure(trail: dict | None) -> bool:
    """Whether a trail's figure IS one printed figure: a citation taken whole, not a sum of rows."""
    if not _is_citation(trail):
        return False
    combine = str(trail.get("combine") or "")
    return combine == "whole" or (not combine and str(trail.get("op") or "first") != "sum")


def _citation_reading(store: dict, basis: str) -> dict | None:
    """Where a model's citation read a line's figure, from the line's trail — or None when the
    trail for this basis is not a citation.

    `{"notes": [the note numbers the cited rows sit in, in citation order], "combine": "whole" |
    "component", "rows": how many rows the current figure's citation names}`. A row cited off a
    statement carries no note, so an empty `notes` means the figure was read on the face.
    """
    slots = [store.get(f"{basis}:{p}") for p in ("current", "prior")]
    slots = [t for t in slots if isinstance(t, dict)]
    if not slots or not all(_is_citation(t) for t in slots):
        return None
    notes: list[str] = []
    for t in slots:
        for i in t.get("inputs") or ():
            n = str((i or {}).get("note") or "").strip()
            if n and n not in notes:
                notes.append(n)
    lead = slots[0]
    # A ROW CITED IN THE NOTES WITH NO NOTE NUMBER — the whole-PDF route reads no note tables, so
    # it can say a figure was read on a notes page but not in which note. Without this it would be
    # worded as read "on the face".
    in_notes = not notes and any((i or {}).get("printed_in") == "notes"
                                 for t in slots for i in (t.get("inputs") or ()))
    return {"notes": notes, "in_notes": in_notes,
            "combine": "whole" if _reads_one_printed_figure(lead) else "component",
            "rows": len([i for i in (lead.get("inputs") or ()) if (i or {}).get("counted", True)])}


def _citation_wording(reading: dict, locale: str = "en") -> tuple[str, str]:
    """The inspector's tag and sentence for a figure a model's citation located."""
    notes = reading.get("notes") or []
    in_notes = bool(reading.get("in_notes")) and not notes
    rows = int(reading.get("rows") or 0)
    where = (_t("in note {n}", locale).replace("{n}", ", ".join(notes)) if notes
             else _t("in the notes", locale) if in_notes
             else _t("on the face of the statement", locale))
    if reading.get("combine") == "component" and rows > 1:
        tag = (_t("added from notes", locale) if notes or in_notes
               else _t("added on the face", locale))
        note = (_t("The sum of the {k} printed rows the model cited, {where}. Each keeps its own "
                   "figure and page — click one to jump to it in the document.", locale)
                .replace("{k}", str(rows)).replace("{where}", where))
        return tag, note
    tag = (_t("read from note {n}", locale).replace("{n}", notes[0]) if notes
           else _t("read from the notes", locale) if in_notes
           else _t("read from the face", locale))
    note = (_t("Read from the printed row the model cited, {where} — the figure as printed, not "
               "computed. Click it to jump to it in the document.", locale)
            .replace("{where}", where))
    if rows > 1:
        note += " " + (_t("The other cited rows are listed with it.", locale))
    return tag, note


def _unprinted_notes(group: list[dict], basis: str, titles: dict[str, str],
                     terms: list[str]) -> tuple[list[str], str | None]:
    """The notes the NOTE column shows for a line of a filing whose statements print no note
    references, and why: ``(numbers, "figure")`` — the notes this figure was read from, which the
    line's own trail names — else ``(numbers, "title")`` — the notes whose title names the line
    (`services.note_titles`) — else ``([], None)``. Only notes the run read (`titles`) are named,
    so every one of them opens. Display only: nothing here links a note for reconciliation."""
    from app.services.note_titles import notes_named

    read_from: list[str] = []
    for x in group:
        for slot, trail in (x.get("derivation") or {}).items():
            if not str(slot).startswith(f"{basis}:") or not isinstance(trail, dict):
                continue
            for i in trail.get("inputs") or ():
                n = _note_key(str((i or {}).get("note") or "").strip()) if (i or {}).get("note") \
                    else None
                if n and n in titles and n not in read_from:
                    read_from.append(n)
    if read_from:
        return read_from[:2], "figure"
    named = notes_named(terms, titles)
    return (named, "title") if named else ([], None)


def _cited_pair(group: list[dict]) -> dict:
    """`{"note": …, "note2": …}` for a concept assembled from several printed lines.

    The contributions' own references, de-duplicated and in citation order — so a concept combined
    from ten lines that all cite note 7 shows one chip, and one whose current and prior figures cite
    different notes shows both. Order is the filing's, not sorted: `note_sort_key` is for LISTING
    notes, while here the first reference is the one the reader should follow first.
    """
    seen: list[str] = []
    for x in group:
        for n in (x.get("note"), x.get("note2")):
            n = (n or "").strip()
            if n and n not in seen:
                seen.append(n)
    return {"note": seen[0] if seen else None,
            "note2": seen[1] if len(seen) > 1 else None}


def _note_sort_key_str(no: str) -> tuple[int, int, str]:
    """Note numbers in the order a filing prints them: by chapter, then numerically, then any
    sub-letter.

    A mainland note number is CHAPTER-QUALIFIED — "七、9" — because a CSRC filing numbers its
    notes within each top-level chapter (see ``notes_extract.qualified_note_number``). Matching a
    leading ``\\d+`` therefore found nothing on such a number and every one of them fell to the
    string tail, which sorted them 七、1, 七、10, 七、11, 七、2 … and after every bare-numbered
    note. The chapter is read as the CJK numeral it is, so 十九 follows 七 rather than preceding it.
    """
    from app.services.notes_extract import split_note_number

    chapter, number = split_note_number(no)
    head = re.match(r"\d+", number or "")
    return (chapter, int(head.group(0)) if head else 10_000, str(no))


def _build_statement(rows: list[dict], template_def: dict | None, statement_type: str,
                     filename: str, basis: str = "consolidated", locale: str = "en",
                     units_ctx: dict | None = None, company: str | None = None,
                     doc_format: str = "", page_count: int = 0,
                     netting_rules: list | None = None,
                     cross_check: "_CrossCheck | None" = None,
                     line_item_set=None,
                     pages: list[dict] | None = None,
                     note_titles: dict[str, str] | None = None) -> dict:
    """Group the real extracted rows into one statement (by the template's sections), so the
    Workspace grid renders real data with its provenance-backed values. Only rows that
    carry a value for the requested `basis` (consolidated / standalone) are shown. Labels are
    resolved in the output `locale` from the template's label_i18n (input=output parity).

    ``line_item_set`` and ``pages`` scope the printed row a calculated line's difference is
    explained by (``explained_by``, see ``services/gap_explanation.py``)."""
    _check = cross_check or _CrossCheck()
    prefix = _stmt_prefix(template_def, statement_type)
    # WHICH BASIS THIS VIEW CAN ACTUALLY SHOW. Asking for a basis the document never labelled used
    # to return nothing, so a filing extracted as company-only rendered an empty Consolidated tab —
    # the default one — with its figures a tab away, and an empty grid reads exactly like a statement
    # the filing does not contain. A document that labelled only ONE basis drew no distinction to
    # filter on, so that basis answers either request; a document that printed Group and Company side
    # by side genuinely has two answers and the request stands. See `services.periods.effective_basis`.
    #
    # Scoped to THIS statement's rows, because the question is per statement: a filing can label its
    # balance sheet on both bases and its income statement on one. Falls back to every row for a view
    # with no canonical-key prefix of its own (the KPIs), which would otherwise never resolve.
    requested_basis = basis
    _scoped = [r for r in rows if (r.get("canonical_key") or "").startswith(f"{prefix}_")]
    basis, basis_why = effective_basis(_scoped or rows, basis)

    def _stamp(spread: dict) -> dict:
        """Say which basis the figures ARE, next to the one that was asked for.

        Never silent: serving the Company's figures under a tab captioned Consolidated without
        saying so would mislabel a real number, which is worse than the empty grid this replaces.
        """
        spread["basis_requested"] = requested_basis
        spread["basis"] = basis
        spread["basis_substituted"] = basis != requested_basis
        spread["basis_reason"] = basis_why
        return spread

    # A statement of changes in equity is not a two-column comparative — its columns are equity
    # COMPONENTS (issued capital, each reserve, retained profits, non-controlling interests,
    # total equity) and its rows are movements through the year. Forcing it into current/prior
    # columns files a component under a period that does not exist, so it gets its own shape.
    if statement_type in _MATRIX_STATEMENTS:
        return _stamp(_build_matrix_statement(
            rows, statement_type, filename, basis=basis, locale=locale, units_ctx=units_ctx,
            company=company, doc_format=doc_format, page_count=page_count,
            template_def=template_def))
    # Two views that are not statements the document prints, but which the document's figures
    # determine: the KPIs computed off them, and everything extracted that reaches no face.
    if statement_type == "kpi":
        return _stamp(_build_kpi_statement(
            rows, filename, basis=basis, locale=locale, company=company,
            doc_format=doc_format, page_count=page_count, template_def=template_def))
    # Several printed lines legitimately share one concept: three depreciation lines roll into
    # "Depreciation and amortisation", two tax payments into "Income tax paid", and an "Others"
    # bucket exists precisely to absorb a handful. Keeping only the first row would drop the
    # rest from the statement silently, so rows are grouped and their values added.
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        k = r.get("canonical_key")
        if k:
            by_key.setdefault(k, []).append(r)

    def has_basis(r: dict) -> bool:
        return bool(_basis_values(r, basis))

    # The template's calculated lines — subtotals, totals, net figures — evaluated from the
    # components the template says they are made of. A subtotal printed on the page is a fourth
    # opinion alongside the lines it is meant to be the sum of; when they disagree, showing the
    # printed one puts a figure on the face that its own components contradict. So the computed
    # figure is what the grid shows, the printed one is kept for the review queue, and their
    # difference becomes a finding rather than a silent inconsistency.
    # Netting is resolved FIRST. It restates a component's displayed figure, and a subtotal
    # computed before that restatement no longer equals the components printed beneath it — the
    # spread would contradict itself on its own face.
    net_cur: dict = {}
    net_prior: dict = {}
    if netting_rules:
        from app.services.netting import compute_netting

        net_cur = compute_netting(rows, netting_rules, basis=basis, period="current")
        net_prior = compute_netting(rows, netting_rules, basis=basis, period="prior")
    netted_cur = {k: _to_num(v["net"]) for k, v in net_cur.items() if v.get("net") is not None}
    netted_prior = {k: _to_num(v["net"]) for k, v in net_prior.items() if v.get("net") is not None}

    calc_cur = _calculated(rows, template_def, basis, "current", locale, netted_cur)
    calc_prior = _calculated(rows, template_def, basis, "prior", locale, netted_prior)
    from app.services.rollups import calculated_nodes
    template_calc_nodes = calculated_nodes(template_def)
    # THE PRINTED ROW THAT EXPLAINS A LINE'S DIFFERENCE, for this statement's calculated lines —
    # from this request's own evaluation and netting, so the row named is the one this grid's
    # arithmetic is short of. Read time only; see `services.gap_explanation`.
    explain_targets = {n["canonical_key"] for kind, n in
                       _template_skeleton(_stmt_node(template_def, statement_type))
                       if kind == "line"} & set(template_calc_nodes)
    explanations = _gap_explanations(
        rows, template_def, basis, cross_check=_check, line_item_set=line_item_set, pages=pages,
        targets=explain_targets, netted_cur=netted_cur, netted_prior=netted_prior,
        calc_cur=calc_cur, calc_prior=calc_prior, locale=locale) if explain_targets else {}
    explained_targets = ({t["canonical_key"]: t for t in _remap_targets(template_def, locale)}
                         if explanations else {})

    # A template child's presentation kind (subtotal / total rows are styled differently in
    # the grid); anything else is a plain line item.
    def _kind_for(role: str | None) -> str:
        return {"subtotal": "subtotal", "total": "total"}.get(role or "", "item")

    provs = _key_provenance(rows, basis)

    def as_calculated(row: dict) -> dict:
        """Put the COMPUTED figure on a calculated line, and keep the printed one out of sight.

        The template says this line is made of other lines, so that is the figure the face
        carries. What the document printed is retained as ``reported1``/``reported2`` — not shown
        as the line's value, because a subtotal that contradicts its own components is a finding,
        not a number — and the review queue is built from exactly that difference.

        Precedence is manual > computed > printed. An analyst's typed value is their answer for
        the line and outranks the arithmetic; a line whose components were never extracted has
        nothing to compute from, so it falls back to the printed figure and says so.
        """
        key = row["id"]
        c1, c2 = calc_cur.get(key), calc_prior.get(key)
        if c1 is None and c2 is None:
            return row                                   # not a calculated line
        row["reported1"], row["reported2"] = row["v1"], row["v2"]
        group = by_key.get(key, [])

        def resolve(period: str, calc, reported):
            """This period's figure and where it came from — decided for THIS period alone.

            Every part of this is per-period on purpose. An analyst who corrects the current
            column has said nothing about last year, and a period whose components were not
            extracted is not made computable by the other period's being so. Deciding either
            question at row level silently rewrites the column nobody touched.
            """
            if any(_edited_for(x, basis, period) for x in group):
                return reported, "manual"
            if calc is not None and calc.computable:
                return calc.value, "calculated"
            # NOT "printed, not computable" when a service ASSEMBLED this figure. Both sentences
            # are about the template's rollup having nothing to compute from, and only one of them
            # is true of the line: Deprec & Impairment (COS) is the PBT note's total depreciation
            # less the operating-expense callout, three note lines the run recorded with their
            # pages — while the rollup names two template siblings the filing never printed. The
            # front end hides a row's contributions when the origin is `reported_uncomputed` (a
            # line with no components extracted has none to show), so calling a derived figure
            # that deleted the only trace back to the source it had.
            # …BUT A MODEL'S CITATION OF THE PRINTED TOTAL ASSEMBLED NOTHING. Every answered line
            # records a trail of the rows it cited, so a total the model located on the face read
            # "assembled from notes" with its one printed row as the "note line". Taken whole, the
            # figure IS the printed one, and the line is what it was before the model answered:
            # printed, and not checkable by its components.
            trails = [(x.get("derivation") or {}).get(f"{basis}:{period}") for x in group]
            trails = [t for t in trails if t]
            if trails and not all(_reads_one_printed_figure(t) for t in trails):
                return reported, "derived"
            return reported, "reported_uncomputed"

        row["v1"], o1 = resolve("current", c1, row["reported1"])
        row["v2"], o2 = resolve("prior", c2, row["reported2"])
        # A PERIOD THE ROLLUP COMPUTED shows the rollup's arithmetic, so a trail's working would
        # describe a figure the line no longer shows.
        if o1 == "calculated":
            row["working1"] = None
        if o2 == "calculated":
            row["working2"] = None
        row["calculated1"] = c1.value if (c1 and c1.computable) else None
        row["calculated2"] = c2.value if (c2 and c2.computable) else None
        row["origin1"], row["origin2"] = o1, o2

        def printed_reference(origin: str, shown, reported):
            """What the filing printed, for the grid to show BESIDE a calculated figure — or None.

            The published figure stays the computed one (the spread and the export carry it); this
            is a reference, so a reader comparing the Workspace with the page sees both numbers
            where they are not the same number. Served only when all three hold: the period's
            figure IS the computation (a manual value is the analyst's answer and a fallback IS the
            printed figure), the filing printed this line, and the two differ by more than the
            cross-check tolerance — the rounding a sum of printed figures can carry. Below that the
            reference would print the same number twice.

            NOT gated on ``_check.compares``. That narrows which differences become review
            findings; what the document printed is a fact about the page either way.
            """
            if origin != "calculated" or shown is None or reported is None:
                return None
            return reported if abs(shown - reported) > _check.tolerance else None

        row["printed1"] = printed_reference(o1, row["v1"], row["reported1"])
        row["printed2"] = printed_reference(o2, row["v2"], row["reported2"])
        # The printed row nothing mapped whose figures account for the difference, in both periods.
        # Only on a line computed in both: a manual or fallback period is not the arithmetic the
        # explanation was measured against. Present on every calculated line, like printed1/2.
        ex = explanations.get(key)
        row["explained_by"] = (
            _explanation_payload(ex, rows, template_def, locale, explained_targets)
            if ex is not None and o1 == o2 == "calculated" else None)
        # The row-level chip summarises the two: a manual value is the most important thing to
        # say about the line, then that anything on it was computed.
        row["origin"] = ("manual" if "manual" in (o1, o2)
                         else "calculated" if "calculated" in (o1, o2)
                         else "derived" if "derived" in (o1, o2)
                         else "reported_uncomputed")
        if row["origin"] == "derived":
            # WHAT IT WAS ASSEMBLED FROM — note lines, or rows printed on the face (a model's sum
            # of the face rows it cited). The chip said "assembled from notes" either way.
            row["derived_from"] = (
                "notes" if any((i or {}).get("note")
                               for x in group for t in (x.get("derivation") or {}).values()
                               if isinstance(t, dict) for i in (t.get("inputs") or ()))
                else "face")
        if row.get("status") == "missing" and (row["v1"] is not None or row["v2"] is not None):
            # The document not printing this line is no longer a gap: the template says what it
            # is made of, and the components were there.
            row["status"] = None

        # A FIGURE A SERVICE DERIVED KEEPS ITS OWN EXPLANATION. The template's rollup is the
        # arithmetic CHECK on such a line, not the account of where the number came from — and
        # for Deprec & Impairment (COS) the two are not even the same claim: the figure is the
        # PBT note's total depreciation less the operating-expense callout (three note lines,
        # each with its page), while the rollup names two template siblings that were never
        # extracted. Overwriting left the row explained by a rollup that says "none of the
        # components were extracted, nothing to compute from" — the analyst was shown a dead end
        # in place of the three lines the figure was actually assembled from.
        #
        # Only where the rollup did NOT produce this period's figure. When it did, the rollup IS
        # the arithmetic and the derivation would be describing a number the row no longer shows.
        # The CURRENT column decides, as every other display choice in this function does.
        derived = row["origin1"] == "derived" and bool(row.get("contributions"))
        source = c1 if (c1 and c1.components) else c2
        if source is not None and not derived:
            # Display only — see item_row. A rollup's rendering ("12,800 + 2,150 + 3,410") is not
            # an expression the server may evaluate on the next edit.
            rollup = (template_calc_nodes.get(key) or {}).get("rollup") or {}
            if not (row.get("kind") == "item" and rollup.get("reported_total_key")):
                row["arithmetic"] = source.formula or row.get("arithmetic")
            # The components ARE the traceability: each with its own figure and the page it was
            # printed on, so a computed subtotal can be taken apart line by line.
            row["contributions"] = [{
                "label": comp.label,
                "canonical_key": comp.canonical_key,
                "v1": _component_value(calc_cur, key, i),
                "v2": _component_value(calc_prior, key, i),
                "method": "calculated" if comp.canonical_key in calc_cur else None,
                "residual": comp.value is None,
                "src": _prov_label(provs.get(comp.canonical_key, (None, None))[0]),
                "source": provs.get(comp.canonical_key, (None, None))[0],
                "src2": _prov_label(provs.get(comp.canonical_key, (None, None))[1]),
                "source2": provs.get(comp.canonical_key, (None, None))[1],
            } for i, comp in enumerate(source.components)]
            # The rows listed are now the rollup's components, not the trail's inputs, so no
            # period may show the trail's working beside them.
            row["working1"] = row["working2"] = None
        diff = None
        if row.get("origin1") == "calculated" and row["v1"] is not None \
                and row["reported1"] is not None:
            diff = row["v1"] - row["reported1"]
        if not derived:
            row["inspector"] = {
                "tag": {"calculated": _t("calculated", locale),
                        "manual": _t("manual override", locale),
                        "derived": _t("computed", locale),
                        "reported_uncomputed": _t("printed, not computable", locale)}[row["origin"]],
                "src": "", "formula": row.get("arithmetic") or row.get("formula") or "",
                "result": "" if row["v1"] is None else f"{row['v1']:,.0f}",
                "note": _calculated_note(row["origin"], diff,
                                         len(source.components) if source else 0, locale,
                                         _check.tolerance),
            }
        # A divergence is the finding; the review queue carries it with the arithmetic — for a line
        # the cross-check compares. Asked of the LINE'S OWN KEY: this read `row.get("k")`, a field no
        # row carries, so under any configured master the status was never set and the inspector's
        # ", and it is in the review queue." never appeared.
        #
        # A LINE CARRYING AN ANALYST'S VALUE STAYS "edited". One period typed over and the other
        # computed and diverging is a real state (the prior year corrected by hand), and "edited" is
        # what the inspector's revert control, its "Edited" tag and the grid's glyph read: replaced
        # by "recon", the analyst's own value could no longer be reverted from the line.
        #
        # So WHETHER THE DIFFERENCE IS IN THE QUEUE travels on its own, per column: `queued1` and
        # `queued2`. The calculated card is evaluated for both columns (`_calculated_checks`), so
        # last year's difference has a card of its own and the inspector names the queue for it.
        diff2 = None
        if row.get("origin2") == "calculated" and row["v2"] is not None \
                and row["reported2"] is not None:
            diff2 = row["v2"] - row["reported2"]
        queued = bool(diff is not None and abs(diff) > _check.tolerance and _check.compares(key))
        queued2 = bool(diff2 is not None and abs(diff2) > _check.tolerance
                       and _check.compares(key))
        row["queued1"], row["queued2"] = queued, queued2
        if (queued or queued2) and row.get("status") != "edited":
            row["status"] = "recon"
        row["confidence"] = row.get("confidence")
        return row

    def _merge_derivation(store: dict, basis_key: str) -> tuple[str | None, list[dict]]:
        from app.services.derivation import merge_for_basis

        return merge_for_basis(store, basis_key)

    # DOES THIS FILING PRINT NOTE REFERENCES ON ITS STATEMENTS? A US 10-K never does; a mainland
    # filing may not (河钢 000709's statements are 项目 | 期末余额 | 期初余额). Where none is printed
    # anywhere, the NOTE column is filled from what the run knows instead (`_unprinted_notes`);
    # where any is, the column stays the printed references, and nothing is added beside them.
    prints_note_refs = any((x.get("note") or x.get("note2")) for x in rows)
    items_by_key = {getattr(i, "key", None): i
                    for i in (getattr(line_item_set, "items", None) or ())}

    def line_terms(key: str, label: str) -> list[str]:
        """The line's own words — its label and its aliases — that a note title may name."""
        item = items_by_key.get(key)
        terms = [label] if label else []
        if item is not None:
            terms += [str(getattr(item, "label", "") or "")]
            terms += [str(a) for a in (getattr(item, "aliases", None) or ())]
            for spellings in (getattr(item, "aliases_i18n", None) or {}).values():
                terms += [str(a) for a in (spellings or ())]
        return [t for t in dict.fromkeys(terms) if t]

    def item_row(key: str, label: str, group: list[dict], kind: str = "item") -> dict:
        """One statement row from every extracted row that mapped to this concept.

        With a single source row this is that row. With several, the values are summed and the
        inspector says how many printed lines went into the figure, so a total that does not
        match any one line on the page is explainable rather than mysterious. Provenance stays
        on the first contributing line, which is where click-to-source lands — carried for BOTH
        periods, because last year's figure is printed somewhere too and is just as much a
        number a reviewer needs to check against the page.

        A LINE CARRIED BY SEVERAL ROWS IS STILL A DERIVED LINE when one of them holds this basis's
        trail and the rest show no figure: a cascade that outranks the printed rows writes onto
        one of them and silences the others (`superseded_by_cascade`). That row is the line's, and
        its trail is the explanation — "Combined from 2 printed lines" with "366,944 + —" was the
        printed rows the rung replaced, not the arithmetic of the figure shown. A trail for the
        OTHER basis explains nothing here.
        """
        def has_trail(x: dict) -> bool:
            return any(str(slot).startswith(f"{basis}:") for slot in (x.get("derivation") or {}))

        def silent(x: dict) -> bool:
            return all((v or {}).get("value") is None for v in _cur_prior(x, basis))

        trail_rows = [x for x in group if has_trail(x)]
        if len(group) == 1 and trail_rows:
            trail_row = group[0]
        elif len(trail_rows) == 1 and all(silent(x) for x in group if x is not trail_rows[0]):
            trail_row = trail_rows[0]
        else:
            trail_row = None
        r = trail_row or group[0]
        cur, prior = _cur_prior(r, basis)
        # WHERE A MODEL'S CITATION READ THIS FIGURE — the face, or a note — when its trail is one.
        reading = _citation_reading(r.get("derivation") or {}, basis) if trail_row else None
        cat, pct = _conf_cat(min((x.get("mapping_confidence") or 0) for x in group)
                             if len(group) > 1 else r.get("mapping_confidence"))
        # An edit to the consolidated figures does not make the standalone ones edited.
        edited_row = next((x for x in group if _edited_for(x, basis)), None)
        edited = edited_row is not None
        # One reader for the figure — the sum of the printed lines, or the analyst's manual
        # value replacing it. See services.periods.concept_value.
        v1 = _concept_value(group, basis, "current")
        v2 = _concept_value(group, basis, "prior")
        inspector = _inspector(r, cur)
        formula = (edited_row or r).get("formula")
        # A stored formula that could not be evaluated again from the lines it names, per period of
        # this basis (`services.formula.reevaluate`): the figure shown is the one last stored.
        formula_errors = {p: msg for p in ("current", "prior")
                          for msg in [((edited_row or r).get("formula_errors") or {})
                                      .get(_slot_id(basis, p))] if msg}
        arithmetic: str | None = None      # display-only rendering of how the figure was reached
        contributions: list[dict] = []
        # HOW THE FIGURE ADDS UP, per period — `services.derivation.working`. Only a derived
        # line has one; the client renders it in the reader's units.
        working1 = working2 = None
        if len(group) > 1 and trail_row is None:
            # A combined figure has to be auditable line by line: each contributing caption with
            # its OWN values and its OWN source location, so every part can be traced back to the
            # page it was printed on. A prose summary cannot be clicked.
            #
            # WHICH LINES ADD, per period. A fact the filing printed twice is counted once
            # (`periods.summable`), so listing every line as an addend would show a column that does
            # not add up to the figure above it — the reader would be left to guess which line the
            # total left out. Marked per period because that is the granularity the figure is.
            adds_cur = {id(x) for x, _ in _summable(group, basis, "current")}
            adds_prior = {id(x) for x, _ in _summable(group, basis, "prior")}
            for x in group:
                c, p = _cur_prior(x, basis)
                contributions.append({
                    "label": x.get("source_label") or "",
                    "canonical_key": x.get("canonical_key"),
                    "v1": _to_num((c or {}).get("value")),
                    "v2": _to_num((p or {}).get("value")),
                    "method": x.get("mapping_method"),
                    # Whether this line was ROUTED here (no specific concept matched) rather than
                    # identified — the difference an analyst needs before accepting the figure.
                    "residual": any("residual_combined" in ((v.get("confidence") or {})
                                                            .get("flags") or [])
                                    for v in (x.get("values") or [])),
                    "src": _prov_label((c or {}).get("provenance")),
                    "source": (c or {}).get("provenance"),
                    # …and the same for the prior period, which sits in its own column on its
                    # own page in a filing that reprints last year's statement.
                    "src2": _prov_label((p or {}).get("provenance")),
                    "source2": (p or {}).get("provenance"),
                    # False for a line whose figure this concept already holds from somewhere else
                    # — the same fact printed on the face and restated in a note, or on two
                    # statements. Shown as evidence, not added.
                    "counted": id(x) in adds_cur,
                    "counted2": id(x) in adds_prior,
                })
            terms = [f"{c['v1']:,.0f}" if c["v1"] is not None else "—" for c in contributions]
            printed = " + ".join(terms)
            # DISPLAY only. This is a rendering of the figures, not an expression: publishing it
            # in `formula` meant the client prefilled its formula box with "100 + 50", sent it
            # back with the next edit, and the server EVALUATED it — so a typed 200 was silently
            # replaced by the recomputed 150. `formula` is reserved for an expression an analyst
            # actually stored.
            arithmetic = printed
            inspector = {**inspector, "tag": "combined",
                         "formula": printed,
                         "result": "" if v1 is None else f"{v1:,.0f}",
                         # Deduped by PLACE, rendered by label — see ``_prov_place``. A dict keyed
                         # on the place keeps first-seen order and one entry per page.
                         "src": " · ".join(_places_once(contributions)),
                         "note": (f"Combined from {len(group)} printed lines that map to this "
                                  f"concept. Each line below keeps its own figure and page — "
                                  f"click one to jump to it in the document.")
                                 + (f" A manual value replaces the combined figure; the printed "
                                    f"lines still add to {printed}." if edited else "")}
        elif trail_row is not None:
            # A figure assembled from note datasets rather than read off a caption — see
            # services.derivation. One printed line never carried it, so the combined-lines
            # branch above cannot explain it, and without this the reviewer got the winning
            # priority and a single page reference. Same contribution shape, same renderer,
            # same click-to-source.
            from app.services import derivation as _derivation

            store = r["derivation"]
            derived_formula, contributions = _merge_derivation(store, basis)
            arithmetic = derived_formula or arithmetic
            slot = store.get(f"{basis}:current") or store.get(f"{basis}:prior") or {}
            tag = "computed"
            if reading is not None:
                # A MODEL'S CITATION IS A READING, NOT A COMPUTATION. Every line the model answers
                # records a trail of the rows it cited, and that trail made the line "computed" —
                # "Assembled by the line_item_llm:1_cited_row rule from the inputs below" — for a
                # figure read off one printed row on the face. The tag and the sentence now say
                # what happened: read from the face or from the note it names, or added up from
                # the rows the model cited.
                tag, note = _citation_wording(reading, locale)
            elif slot.get("version"):
                # A TRAIL THAT RECORDS ITS ARITHMETIC says so in the working below, input by
                # input; the note names the rule and nothing it would have to count.
                note = _t("Assembled by the {method} rule from the inputs below; each keeps its "
                          "own figure and page — click one to jump to it in the document.",
                          locale).replace("{method}", str(slot.get("method") or "extraction"))
            else:
                counted = [c for c in contributions if c["counted"] and c["v1"] is not None]
                note = (f"Assembled from {len(counted)} note "
                        f"{'line' if len(counted) == 1 else 'lines'} by the "
                        f"{store.get(f'{basis}:current', {}).get('method') or 'extraction'} "
                        f"rule. Each input below keeps its own figure and page — click "
                        f"one to jump to it in the document.")
            inspector = {**inspector, "tag": tag,
                         "formula": derived_formula or "",
                         "result": "" if v1 is None else f"{v1:,.0f}",
                         "src": " · ".join(_places_once(contributions)),
                         "note": note}

            def working_for(period: str, shown):
                value = slot_for(r, basis, period)
                return _derivation.working(
                    store, basis, period, shown=shown,
                    edited=any(_edited_for(x, basis, period) for x in group),
                    flags=list(r.get("flags") or [])
                    + list(((value or {}).get("confidence") or {}).get("flags") or []))

            working1, working2 = working_for("current", v1), working_for("prior", v2)
        notes = {}
        for x in group:
            for slot, meta in (x.get("edit_comments") or {}).items():
                b, _, per = str(slot).partition("/")
                if b == basis and (meta or {}).get("text"):
                    notes[per] = meta
        cited_notes = _cited_pair(group)
        listed_notes = sorted({n for x in group for n in (x.get("notes") or [])},
                              key=_note_sort_key_str) or None
        note_by = None
        if not cited_notes["note"] and not prints_note_refs:
            unprinted, note_by = _unprinted_notes(group, basis, note_titles or {},
                                                  line_terms(key, label))
            if unprinted:
                cited_notes = {"note": unprinted[0],
                               "note2": unprinted[1] if len(unprinted) > 1 else None}
                listed_notes = unprinted
        return as_calculated({
            "id": key, "label": label or r.get("source_label"),
            "source_label": r.get("source_label"), "kind": kind,
            # WHERE THE NOTE COLUMN'S NOTES CAME FROM when the statements print none: "figure" —
            # the note this figure was read from; "title" — a note whose title names the line.
            # Absent for a reference the statement printed. Display only; see `_unprinted_notes`.
            **({"note_by": note_by} if note_by and cited_notes["note"] else {}),
            # THE NOTES THE CONTRIBUTING LINES CITE, in the order they were cited, first two.
            # `note2` was hardcoded None, so a concept whose periods cite different notes ("10"
            # current, "10a" prior) lost the second linkage here even once the rows carried it —
            # which is the exact case the grid keeps two chips for.
            **cited_notes,
            "status": "edited" if edited else None,
            # WHERE THE FIGURE WAS PRINTED and WHICH ANALYST SECTION it belongs to, carried from the
            # contributing rows. Not the same question as ``origin`` below, which says whether the
            # figure was read off the document or typed by an analyst — a row can be printed on the
            # face and still carry a manual value.
            #
            # ``face`` when ANY contributing line was printed on a statement face: a concept whose
            # figure comes partly from the face is a face figure, and a reader needs to know the
            # weaker case (it came only from a note) rather than have it averaged away.
            "printed_in": ("face" if any(x.get("printed_in") == "face" for x in group)
                           else next((x.get("printed_in") for x in group
                                      if x.get("printed_in")), None)),
            "bucket": next((x.get("bucket") for x in group if x.get("bucket")), None),
            "bucket_label": next((x.get("bucket_label") for x in group
                                  if x.get("bucket_label")), None),
            # The notes that DETAIL this figure — every note any contributing line cites and that
            # the run actually extracted, so the linkage cannot offer detail that is not there.
            "notes": listed_notes,
            # No confidence object at all when nothing measured one, rather than a category beside a
            # made-up percentage: `_conf_cat` used to answer ('med', 60) for a row that carries no
            # mapping confidence, and the inspector printed "60% confidence" over a figure nothing
            # had scored. The screen already renders the badge only when this key is present.
            "confidence": ({"cat": cat, "pct": pct} if pct is not None else None),
            "editable": True,
            "origin": "manual" if edited else "extracted",
            # Why a figure was overridden, per period — kept beside the number it explains.
            "comments": notes or None,
            "formula": formula, "arithmetic": arithmetic, "inspector": inspector,
            "formula_errors": formula_errors or None,
            # Present only when more than one printed line was combined into this figure.
            "contributions": contributions or None,
            "working1": working1, "working2": working2,
            "v1": v1, "v2": v2,
            # Structured source location of each period's value, so the Workspace's live viewer
            # can hyperlink BOTH figures in the row to the page+bbox (PDF) or sheet+cell (Excel)
            # they were printed at — the prior year is a number a reviewer checks too.
            "source": (cur or {}).get("provenance"),
            "source2": (prior or {}).get("provenance"),
        })

    # A template line that wasn't extracted (or has no value for this basis) still appears, so
    # the analyst sees the FULL template skeleton and can spot/fill gaps — just with blank values.
    # A CALCULATED line is a different case entirely: the document never had to print it for the
    # spread to carry it, so as_calculated fills it in from its components.
    def blank_row(key: str, label: str, kind: str = "item") -> dict:
        return as_calculated({
            "id": key, "label": label, "source_label": None, "kind": kind,
            "note": None, "note2": None, "status": "missing",
            "confidence": None, "editable": True, "formula": None, "origin": "extracted",
            "comments": None,
            "inspector": {"tag": _t("not extracted", locale), "src": "", "formula": "",
                          "result": "", "note": _t("This template line was not found in the "
                                                    "document's extraction for this basis. Enter "
                                                    "a value to record it manually.", locale)},
            "v1": None, "v2": None, "source": None, "source2": None, "arithmetic": None,
        })

    # Show the full template skeleton only when this statement+basis is actually present in the
    # document. If the basis wasn't extracted at all (e.g. no standalone figures), the grid stays
    # empty rather than implying an all-blank statement that the filing never contained.
    basis_present = any(
        has_basis(r) for r in rows if (r.get("canonical_key") or "").startswith(f"{prefix}_")
    )

    out: list[dict] = []
    seen: set[str] = set()
    stmt = _stmt_node(template_def, statement_type)
    def emit(key: str, label: str, kind: str) -> None:
        seen.add(key)
        group = [r for r in by_key.get(key, []) if has_basis(r)]
        out.append(item_row(key, label, group, kind) if group
                   else blank_row(key, label, kind))

    if stmt and basis_present:
        # THE TEMPLATE IS THE WHOLE STATEMENT. Every declared section and line appears (extracted or
        # not, so a gap is visible and fillable), in the order the template declares them, and
        # nothing else appears at all.
        #
        # What used to follow this loop was an "Other extracted items" section: any row whose
        # canonical_key carried this statement's prefix but was not one of the template's declared
        # children, rendered as real statement rows and appended AFTER every template section. It was
        # the in-statement successor of `_build_additional_items_statement`, removed for exactly this
        # reason, and it did two kinds of damage. It ADDED lines the template does not define, which
        # the spread is not allowed to do — a spread is only comparable across filings if its shape
        # is the template's. And against a run pinned to a superseded template it appended the very
        # lines whose position a template revision had corrected, so a fixed line order still
        # rendered with the totals at the end.
        #
        # A mapped figure still never vanishes in silence: an off-template row is raised as an
        # `off_template` review finding carrying a re-map offer (see `_build_review`), which both
        # says the figure reaches no spread and offers the control that fixes it.
        # A lone section that is the statement's only section groups nothing, so its header would
        # just repeat the tab's own title (e.g. a "Notes" heading atop the Notes tab).
        single_section = len((stmt or {}).get("sections") or []) == 1
        for kind, node in _template_skeleton(stmt):
            if kind == "section":
                if single_section:
                    continue
                out.append({"id": f"sec_{node.get('node_id', '')}", "label": _loc(node, locale),
                            "kind": "section", "v1": None, "v2": None})
            else:
                emit(node["canonical_key"], _loc(node, locale), _kind_for(node.get("role")))
    elif template_def is None:
        # NO TEMPLATE WAS PINNED to this run — `ExtractionOptions.template_version_id` defaults to
        # None and the upload screen allows it — so there is no declared shape to render and no
        # declaration for a row to be outside of. `_template_for_run` documents this fallback: the
        # statement is the extracted concepts themselves, under their own printed captions, in the
        # order they were read. No "Other" heading, because with no skeleton nothing is other.
        for r in rows:
            k = r.get("canonical_key") or ""
            if k.startswith(f"{prefix}_") and k not in seen and has_basis(r):
                emit(k, r.get("source_label") or "", "item")

    # WHY THE GRID IS EMPTY, when it is. Both causes used to be one indistinguishable blank, under a
    # callout ("Values are read deterministically from the source") that asserts figures are being
    # shown — so an analyst went back to the filing hunting for lines that were never going to
    # appear. Stated in the order they are decided: a template declaring no statement of this type
    # answers the question completely, and only then does the basis matter.
    # WHY THE GRID IS EMPTY, when it is. The causes used to be one indistinguishable blank, under a
    # callout ("Values are read deterministically from the source") that asserts figures are being
    # shown — so an analyst went back to the filing hunting for lines that were never going to
    # appear. Ordered most-specific first, because each earlier cause makes the later ones moot and
    # naming the wrong one sends the reader to the wrong place: a template defect is not fixed by
    # widening the page scope.
    refused = None
    if not out:
        refused = _statement_refusal(
            "statement_not_in_template" if stmt is None and template_def is not None
            else "template_declares_no_lines" if stmt is not None and not _template_skeleton(stmt)
            else "basis_not_extracted", locale)

    # Face-line containment netting: reduce a target line by the lines already included in it
    # (e.g. cost of sales inclusive of admin / S&M), showing the net value + formula. Signed and
    # non-destructive — the raw figure is preserved in the inspector for audit.
    if net_cur or net_prior:
        for r in out:
            if r.get("kind") != "item":
                continue
            nc, np = net_cur.get(r["id"]), net_prior.get(r["id"])
            # A figure the analyst typed is the answer for that line; an automatic restatement
            # must not quietly overwrite it. Decided per period: an edit to the current column
            # says nothing about last year, and suppressing netting there would silently show the
            # gross figure instead.
            group = by_key.get(r["id"], [])
            if nc and any(_edited_for(x, basis, "current") for x in group):
                nc = None
            if np and any(_edited_for(x, basis, "prior") for x in group):
                np = None
            if not nc and not np:
                continue
            info = nc or np
            # A restated figure is no longer the computation a printed reference was set beside. Null, not
            # absent: the inspector reads an absent field as an older payload and falls back to its own rule.
            if nc:
                r["v1"] = _to_num(nc["net"])
                if "printed1" in r:
                    r["printed1"] = None
                # …and the working, which explains the figure the netting replaced.
                if "working1" in r:
                    r["working1"] = None
                if "queued1" in r:
                    r["queued1"] = False
            if np:
                r["v2"] = _to_num(np["net"])
                if "printed2" in r:
                    r["printed2"] = None
                if "working2" in r:
                    r["working2"] = None
                if "queued2" in r:
                    r["queued2"] = False
            # …and neither is it the difference an explanation accounted for.
            if "explained_by" in r:
                r["explained_by"] = None
            r["formula"] = info["formula"]
            r["status"] = "recon"
            raw = info["raw"]
            note = info.get("label") or _t("Contained lines netted out.", locale)
            r["inspector"] = {"tag": "netted", "src": (r.get("inspector") or {}).get("src", ""),
                              "formula": info["formula"], "result": info["net"],
                              "note": f"{note} {_t('Raw', locale)}: {raw}."}

    # EVERY KEYED ROW'S OWN TRAIL, INCLUDING THE SUB-LINES THE GRID CANNOT SHOW.
    #
    # WHY IT IS A SIBLING MAP AND NOT A FIELD ON A ROW. This statement is built from the
    # TEMPLATE's sections, so the 77 sub-line items are not in `rows` at all — they are not
    # template nodes. But a derived parent's contributions now name the sub-line they came
    # from (`stages/note_sourced._cascade_input`), so the grid can offer that hop and then has
    # nowhere to go: the sub-line's own citations, which are the thing worth opening, live on a
    # row the client was never sent.
    #
    # Keyed by canonical key so a contribution resolves with a lookup rather than a search,
    # and FLAT rather than nested because the chain can be more than two deep — a parent names
    # a sub-line, and a sub-line assembled from several notes names each of those. Nesting
    # would fix the depth at whatever this function happened to build.
    #
    # ONLY ROWS WITH A TRAIL. A row read straight off one caption explains itself through its
    # own provenance, and an entry for it would say nothing.
    traces: dict[str, dict] = {}
    from app.services import derivation as _derivation

    def trace_working(tr: dict, carriers: list[dict], period: str) -> dict | None:
        """One hop's working, against the figure its line shows — so a sub-line opened in the
        inspector says, in one line, whether its own inputs add up to it."""
        value = slot_for(tr, basis, period)
        return _derivation.working(
            tr["derivation"], basis, period, shown=_concept_value(carriers, basis, period),
            edited=any(_edited_for(x, basis, period) for x in carriers),
            flags=list(tr.get("flags") or [])
            + list(((value or {}).get("confidence") or {}).get("flags") or []))

    for tr in rows:
        trace_key = tr.get("canonical_key")
        if not trace_key or trace_key in traces or not tr.get("derivation"):
            continue
        trace_formula, trace_contributions = _merge_derivation(tr["derivation"], basis)
        if not trace_contributions:
            continue
        carriers = by_key.get(trace_key, [tr])
        traces[trace_key] = {
            "label": tr.get("source_label") or trace_key,
            "formula": trace_formula or "",
            "method": tr.get("mapping_method"),
            "printed_in": tr.get("printed_in"),
            "contributions": trace_contributions,
            "working1": trace_working(tr, carriers, "current"),
            "working2": trace_working(tr, carriers, "prior"),
        }

    basis_label = _BASIS_LABEL_I18N.get(basis, {}).get(locale, basis.title())
    return _stamp({
        "statement": statement_type,
        "label": _stmt_label(template_def, statement_type, locale),
        "basis": basis, "periods": _period_labels(rows, basis, locale),
        "currency": (units_ctx or {}).get("currency") or "",
        "currency_symbol": "", "units": (units_ctx or {}).get("units_label") or "",
        # The detected source magnitude (e.g. 1000 for "in thousands"); the Workspace units
        # selector converts relative to this so it never double-scales already-scaled figures.
        "units_scale_factor": _to_num((units_ctx or {}).get("scale_factor")) or 1.0,
        # Document shape so the Workspace picks the right live viewer (PDF pages vs Excel cells).
        "format": doc_format, "page_count": page_count,
        "rows": out,
        # The trail for every keyed row that has one, sub-lines included — see where it is
        # built. A client walks the chain from a contribution's `canonical_key`.
        "traces": traces,
        # Null when the statement is being served. See `_statement_refusal`.
        "refused": refused,
        "viewer": {
            "company": company or filename, "subtitle": _t("Extracted statement", locale),
            "chips": [{"label": basis_label, "active": True}],
            "callout": _t("Values are read deterministically from the source; mapping is by the "
                          "ensemble. Open the extraction view for click-to-source provenance.",
                          locale) if refused is None else refused["message"],
        },
    })


@router.get("/{document_id}/statement", dependencies=[Depends(authorized_document)])
def get_document_statement(
    document_id: str,
    statement: str = Query("balance_sheet"),
    basis: str = Query("consolidated"),
    locale: str = Depends(output_locale),
    run_id: str | None = Query(None),
    session: Session = Depends(db),
) -> dict:
    """One statement of a document's real extraction, grouped for the Workspace grid,
    with labels resolved in the output `locale`. Reads the latest run, or one NAMED historical
    run when ``run_id`` is given — the same run a caller picked off ``list_document_runs``."""
    from app.db.models import Document

    doc = session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    run = _run_for_read(session, document_id, run_id)
    if run is None or not run.result:
        raise HTTPException(status_code=404, detail="No extraction run yet for this document")
    template_def = _template_for_run(session, run)
    # Consolidated and standalone are extracted in one pass; the grid shows the requested
    # basis (empty if the source didn't present that basis).
    lis = _line_item_set_for_run(session, run)
    spread = _build_statement(_served_rows(run), template_def, statement,
                              doc.filename or "document", basis, locale,
                              run.result.get("units"), company=run.result.get("entity"),
                              doc_format=run.result.get("format") or doc.fmt or "",
                              page_count=run.result.get("page_count") or doc.page_count or 0,
                              # Apply only the netting the LLM confirmed for this document (cached at
                              # extraction); the configured netting policies are candidates, not results.
                              netting_rules=run.result.get("netting") or [],
                              cross_check=_CrossCheck.of(lis),
                              # What scopes the printed row a calculated line's difference is
                              # explained by: the set's sections and the classified pages.
                              line_item_set=lis, pages=run.result.get("pages") or [],
                              # The notes the run read, by number, for the NOTE column of a filing
                              # whose statements print no note references (`_unprinted_notes`).
                              note_titles=_column_note_titles(run.result.get("note_details")
                                                              or []))
    # Which template version this spread's SHAPE came from, and whether a newer one exists. Added
    # here rather than inside `_build_statement`, which is a pure function of a definition and has no
    # session to ask the question with — and the question is about the row in the table, not about
    # the definition. See `_superseded_template`: stated, never acted on.
    spread["superseded_template"] = _superseded_template(session, run)
    # The pages this run did not read, and why (services/unread_pages.py): the Workspace says so in
    # one banner, because a statement on them reads exactly like one the filing does not print.
    spread["unread_pages"] = list(run.result.get("unread_pages") or [])
    return spread


def _note_key(raw) -> str | None:
    """A note's number as the filing prints it — the key the notes index and detail are served on.

    A STRING, not an int. This parsed to ``int`` and returned None on failure, which silently
    dropped every note a filing does not number with a bare integer: a table printed as "16(b)" or
    "7A" was absent from the index, absent from its own detail route, and absent from the face rows
    grouped by note — the note existed, was linked, was filed in its section, and could not be
    opened. Parsing the leading integer instead is not the fix either: it merges a table numbered
    "16(b)" with one numbered "16" and serves the two as one note.

    Order comes from ``_note_sort_key_str`` (numerically, sub-letter after), so the index still
    reads in the order the filing prints, which is what the int key was really providing.
    """
    key = str(raw).strip() if raw is not None else ""
    return key or None


def _rows_by_note(rows: list[dict]) -> dict[str, list[dict]]:
    """Face rows grouped by the note they cite — the "linked line" the notes screen names.

    Keyed off the row's RESOLVED linkage (``notes``, see ``extractions._linked_notes``) rather than
    off the note column as printed. A row citing "16(b)" of a table numbered "16" belongs under
    note 16; re-deriving that here from the printed token would file it under nothing, and would be
    a fourth place answering "which notes does this row cite" — the rule lives in
    ``LineItem.cited_notes_among`` and the linkage is what it produced.

    The printed column is the fallback for a run stored before rows carried their linkage.
    """
    grouped: dict[int, list[dict]] = {}
    for r in rows:
        cited = r.get("notes") or ([r.get("note")] if r.get("note") else [])
        for raw in cited:
            n = _note_key(raw)
            if n is not None:
                grouped.setdefault(n, []).append(r)
    return grouped


# A CONTINUATION HEADING, in the forms an HKEX filing prints: "(Continued)", "（續）", "(续)".
_CONTINUED = re.compile(r"\(\s*cont(?:inued|\.)?\s*\)|[（(]\s*[續续]\s*[)）]", re.IGNORECASE)


def _note_index(details: list[dict]) -> dict[str, dict]:
    """One entry per NOTE, gathering every table the filing printed under that number.

    THIS USED TO BE A DICT COMPREHENSION keyed by the note number, which meant a note printed as
    more than one table did not merge — it OVERWROTE. Extraction builds a table per (heading
    occurrence, page), so a note continued across pages with its heading repeated arrives here
    several times, and the last one won. Measured on a 270-page bilingual HKEX filing: 63 tables
    for 28 notes, note 38 in seven of them, notes 15 and 20 in five, note 6 in four. Every symptom
    an analyst saw came from that one line:

    * every title read "(Continued)", because the last table is a continuation;
    * a note's detail pane showed the last fragment's rows — sometimes a single stray row — and
      called it the note;
    * the page served was the LAST fragment's, so click-to-source jumped to a continuation page
      while the note's own heading and table sat on an earlier one. Two page numbers for one note,
      and a link that lands on neither the note nor what the pane was showing.

    So the note is assembled instead: rows concatenated in printed order, the page being where the
    note STARTS, and ``pages`` listing every page it spans so the viewer can say so.

    THE TABLES ARE NOT MERGED IN THE MODEL, and the distinction is the point. For READING, the note
    number is the unit — an analyst asked for note 22 and a page break is not part of its meaning.
    For ARITHMETIC it is not: a tax note prints the components in one table and the effective-rate
    RECONCILIATION in another, and ``map_line_items``'s decomposition has to be able to tell them
    apart or it counts a restated component twice. ``doc.notes`` therefore keeps one entry per
    printed table and this index — the presentation layer — is where they become one note.
    """
    out: dict[str, dict] = {}
    tables_of: dict[str, int] = {}
    for d in details:
        n = _note_key(d.get("no"))
        if n is None:
            continue
        page = d.get("page") or 0
        # WHICH PRINTED TABLE each row came from, and its page — the Notes screen shows a note's
        # tables one by one (`_note_tables`), not as one grid of every column any of them prints.
        k = tables_of[n] = tables_of.get(n, -1) + 1
        tagged = [{**r, "_table": k, "_table_page": d.get("printed_page") or page or None}
                  for r in (d.get("rows") or [])]
        cur = out.get(n)
        if cur is None:
            out[n] = {**d, "rows": tagged,
                      "pages": [page] if page else [],
                      # Kept as (sheet, folio) pairs so the folio of the note's FIRST page can be
                      # named after the sheet pages are sorted. A folio is a string and sorts
                      # lexicographically ('100' < '99'), so it can never be the sort key.
                      "printed_by_page": ({page: d.get("printed_page")}
                                          if page and d.get("printed_page") else {})}
            continue
        cur["rows"].extend(tagged)
        if page and d.get("printed_page"):
            cur.setdefault("printed_by_page", {})[page] = d["printed_page"]
        if page:
            if page not in cur["pages"]:
                cur["pages"].append(page)
            # The note starts at the LOWEST page it was printed on. Not the first one seen: the
            # order tables arrive in is page order today, and a note's start must not depend on
            # that staying true.
            if not cur.get("page") or page < cur["page"]:
                cur["page"] = page
        # A continuation heading names the note no worse than the original, but it names it less
        # well, so the first non-continuation title wins.
        if _CONTINUED.search(cur.get("title") or "") and not _CONTINUED.search(d.get("title") or ""):
            cur["title"] = d.get("title")
    for d in out.values():
        d["pages"] = sorted(d["pages"])
        by_page = d.pop("printed_by_page", {}) or {}
        d["printed_pages"] = [f for f in (by_page.get(pg) for pg in d["pages"]) if f]
        d["printed_page"] = by_page.get(d.get("page")) if d.get("page") else None
    return out


def _note_row_kind(row: dict) -> str | None:
    """Map a note-detail row's role to the frontend's emphasis kind: 'tot' for a total,
    'sub' for a subtotal. Falls back to a label heuristic when the role is a plain line but
    the caption clearly reads as a total."""
    role = (row.get("role") or "line").lower()
    if role == "total":
        return "tot"
    if role == "subtotal":
        return "sub"
    if role == "line" and re.match(r"\s*(total|net\b)", (row.get("label") or "").lower()):
        return "tot"
    return None


def _fmt_amt(v) -> str:
    try:
        return f"{float(v):,.0f}"
    except (TypeError, ValueError):
        return str(v)


def _entry_column(entry: dict) -> str:
    """Which COLUMN a reconciliation entry compared, as ``basis/period`` — the same spelling the
    review card's ``where`` uses for the same pair.

    Reconciliation records one entry per (face line, note, basis, period) and ``_TIE_PERIODS`` is
    ("current", "prior") (stages/reconcile.py), so an ordinary comparative filing holds TWO entries
    for one face line. A residual printed without its column is a figure the reader cannot place:
    the Notes screen listed one face line twice, under two different residuals, with no column named.
    """
    return f"{entry.get('basis') or '—'}/{entry.get('period_label') or '—'}"


def _reconciliation_text(entries: list[dict], note_no: str) -> str | None:
    """A human-readable note→face reconciliation summary for one note, from the reconcile
    stage's entries. Prefers the consolidated / current-period entry.

    One note can break down SEVERAL face lines (reconcile.py records an entry per face line, and
    ``link_notes`` has a first-class relationship for it), so when more than one of them does not
    tie this says how many and names each residual. Printing the best-graded entry's residual alone
    read as "the note is out by 20" over a second face line out by 2,000,000 — a number that was
    not about the sentence it sat in.

    COUNT AND NAME WHAT THE SENTENCE CLAIMS. ``mine`` spans every basis AND period for the note, so
    ``len(untied)`` counted reconciliation ENTRIES while the sentence called them "face lines": a
    comparative filing whose ONE face line missed on both columns read "does not tie to 2 of the face
    lines it supports" and then listed that line twice under two different residuals with no column
    named. Face lines and columns are now counted separately, each residual says which column it
    belongs to, and the "Face figure … → reconciled …" clause above says which column IT is about —
    it is taken from ``mine[0]``, the best-graded entry, while the residual list spans all of them.
    """
    # Both sides through ``_note_key``, so this compares a key with a key. The caller passes the
    # route's own path value and a reconciliation entry carries whatever the pipeline recorded —
    # "12" and 12 are the same note, and a bare == between them silently found nothing.
    want = _note_key(note_no)
    mine = [e for e in entries if _note_key(e.get("note_number")) == want]
    if not mine:
        return None
    # An entry we could actually grade says more than an unconfirmed one, so prefer it; then
    # prefer the consolidated / current-period view.
    mine.sort(key=lambda e: (tie_status(e) == "unconfirmed",
                             e.get("basis") != "consolidated",
                             e.get("period_label") != "current"))
    e = mine[0]
    raw, sub, rec = e.get("raw_face"), e.get("subtracted"), e.get("reconciled")
    resid = e.get("residual")
    status = tie_status(e)
    parts: list[str] = []
    try:
        if abs(float(sub)) > 0:
            parts.append(
                f"Face figure {_fmt_amt(raw)} less {_fmt_amt(sub)} of note detail already "
                f"carried as separate line items → reconciled {_fmt_amt(rec)} "
                f"({_entry_column(e)}).")
    except (TypeError, ValueError):
        pass
    if status == "tied":
        parts.append(f"The note total ties to the face figure ({_entry_column(e)}, residual "
                     f"{_fmt_amt(resid)}).")
    elif status == "untied":
        # EVERY face line this note fails to tie to, in the same sentence. `e` is the best-graded
        # entry; with a second face line out by a different amount, naming only this residual states
        # a figure that is not about the note as a whole.
        untied = sorted([u for u in mine if tie_status(u) == "untied"],
                        key=lambda u: (str(u.get("face_key") or ""), _entry_column(u)))
        # The noun in the sentence is "face lines", so the count is of face LINES; the number of
        # comparisons that missed is its own quantity and is stated as its own.
        lines = {str(u.get("face_key") or "—") for u in untied}
        if len(untied) > 1:
            each = "; ".join(f"{u.get('face_key') or '—'} ({_entry_column(u)}) "
                             f"{_fmt_amt(u.get('residual'))}" for u in untied)
            noun = "face line" if len(lines) == 1 else "face lines"
            parts.append(f"The note total does not tie to {len(lines)} of the {noun} it supports, "
                         f"on {len(untied)} of the columns compared — residual by face line and "
                         f"column: {each} (flagged for review).")
        else:
            parts.append(f"The note total does not tie to the face figure — residual "
                         f"{_fmt_amt(resid)} ({_entry_column(e)}) (flagged for review).")
    else:
        parts.append("This note is not a breakdown of the face figure it is cited from, so no "
                     "tie is asserted.")
    return " ".join(parts)


_BASIS_WORD = {"consolidated": "Group", "standalone": "Company"}


def _note_table_rows(rows: list[dict], periods: list[str]) -> dict:
    """EVERY COLUMN THE NOTE PRINTS, under its printed heading, for the Notes screen.

    A note is not always two years. A PP&E note prints Land | Buildings | Plant | Total, a
    fair-value table its three levels and a total, an ageing schedule its buckets, a PRC note
    期末余额 · 账面余额 | 坏账准备 | 期初余额 · …. This used to key each figure by its period label or
    period display, so a wide table's columns were "current, prior, col2 …", and two columns whose
    header printed the same year collapsed into one — the second's figures overwriting the first's.

    A column is now identified by WHERE the figure stands — the printed column the laid-out table
    names (`note_columns.notes_layout`, the reading the model's requests are built from, served as
    `column`), else its basis and positional key — and headed by what is printed over it: that
    name, else the reader's `column_heading`, else the period display, else the period itself
    (`periods`), else "Column N". Columns are ordered as printed: by the matrix's column index, else
    by where their figures sit across the page, else by first appearance. Two columns printing the
    same heading are told apart by basis ("· Group" / "· Company"), else by number.

    A line of the column header is not a row (`header_line`). Each row carries its block (the
    sub-heading it sits under — "Cost", "Accumulated depreciation") and, on a laid-out table, the
    period of that block as one of `periods`, so a note printing a 2024 block above a 2023 block
    reads as two years and not one.

    ``layout`` is "columns" for a table whose columns are not periods, "periods" otherwise.
    """
    live = [r for r in rows if not r.get("header_line")]
    laid = any(v.get("column") for r in live for v in (r.get("values") or []))

    def col_id(v: dict) -> tuple:
        if v.get("column"):
            return ("column", str(v["column"]))
        return ("period", str(v.get("basis") or ""), str(v.get("period_label") or ""))

    def period_name(slot: str | None) -> str:
        if slot == "current" and periods:
            return str(periods[0]).strip()
        if slot == "prior" and len(periods) > 1:
            return str(periods[1]).strip()
        return ""

    cols: dict[tuple, dict] = {}
    for r in live:
        for v in r.get("values") or []:
            cid = col_id(v)
            c = cols.setdefault(cid, {"first": len(cols), "xs": [], "idx": [], "heads": {},
                                      "basis": str(v.get("basis") or ""),
                                      "slot": str(v.get("period_label") or "")})
            head = str(v.get("column") or v.get("column_heading") or v.get("period_display")
                       or "").strip()
            if head:
                c["heads"][head] = c["heads"].get(head, 0) + 1
            box = ((v.get("provenance") or {}).get("bbox") or {})
            if isinstance(box.get("x0"), (int, float)):
                c["xs"].append(float(box["x0"]))
            if isinstance(v.get("column_index"), int):
                c["idx"].append(v["column_index"])

    def median(xs: list[float]) -> float:
        xs = sorted(xs)
        return xs[len(xs) // 2]

    ordered = list(cols.items())
    if ordered and all(c["idx"] for _cid, c in ordered):
        ordered.sort(key=lambda kv: (median(kv[1]["idx"]), kv[1]["first"]))
    elif ordered and all(c["xs"] for _cid, c in ordered):
        ordered.sort(key=lambda kv: (median(kv[1]["xs"]), kv[1]["first"]))
    else:
        ordered.sort(key=lambda kv: kv[1]["first"])

    headings: list[str] = []
    for n, (cid, c) in enumerate(ordered, 1):
        head = max(c["heads"].items(), key=lambda kv: (kv[1], -len(kv[0])))[0] if c["heads"] else ""
        headings.append(head or period_name(c["slot"]) or f"Column {n}")
    bases = {c["basis"] for _cid, c in ordered}
    seen: dict[str, int] = {}
    # Decided on the headings as read, before any is renamed: counting while renaming left the last
    # of three "2024" columns unlabelled, because by then it was the only one still called that.
    repeated = {h for h in headings if headings.count(h) > 1}
    for i, (cid, c) in enumerate(ordered):
        if headings[i] in repeated and len(bases) > 1 and c["basis"] in _BASIS_WORD:
            headings[i] = f"{headings[i]} · {_BASIS_WORD[c['basis']]}"
    for i, head in enumerate(headings):
        if headings.count(head) > 1:
            seen[head] = seen.get(head, 0) + 1
            if seen[head] > 1:
                headings[i] = f"{head} ({seen[head]})"
    if not ordered:
        headings = [str(p).strip() for p in periods if str(p).strip()]

    table_rows: list[dict] = []
    for r in live:
        by_col = {col_id(v): v.get("value") for v in (r.get("values") or [])}
        block_period = period_name(r.get("block_period")) if laid else ""
        table_rows.append({
            "label": r.get("label", ""),
            "section": (r.get("block") or r.get("group") or r.get("group_hint") or None),
            **({"kind": _note_row_kind(r)} if _note_row_kind(r) else {}),
            **({"period": block_period} if block_period else {}),
            "values": {headings[i]: by_col.get(cid) for i, (cid, _c) in enumerate(ordered)}})

    return {"layout": "columns" if laid else "periods", "columns": headings,
            "rows": table_rows}


def _note_tables(rows: list[dict], periods: list[str]) -> list[dict]:
    """THE NOTE'S TABLES, ONE BY ONE, each with every column it prints (`_note_table_rows`).

    A note prints several tables more often than one: a receivables note its classification, its
    ageing and its allowance movement; a PP&E note one table per year. Laid side by side in one
    grid they made 13 to 16 columns, most of every row empty — measured on 河钢股份 000709, where
    42 notes were wide. A table is the rows of one printed table (`_note_index`'s `_table`), split
    again where a new column header is printed inside it (`header_line`), and joined back to the
    table before it when it prints the same columns — a table continued over a page break.

    Each is `{"columns", "layout", "rows", "page"}`, in printed order.
    """
    groups: list[list[dict]] = []
    last_table = object()
    for r in rows:
        table = r.get("_table", 0)
        new_header = bool(r.get("header_line")) and bool(groups) and any(
            not x.get("header_line") for x in groups[-1])
        if table != last_table or new_header:
            groups.append([])
            last_table = table
        groups[-1].append(r)
    out: list[dict] = []
    for g in groups:
        built = _note_table_rows(g, periods)
        if not built["rows"]:
            continue
        built["page"] = next((r.get("_table_page") for r in g if r.get("_table_page")), None)
        if out and out[-1]["columns"] == built["columns"]:
            out[-1]["rows"].extend(built["rows"])
            continue
        out.append(built)
    return out


@router.get("/{document_id}/notes", dependencies=[Depends(authorized_document)])
def get_document_notes(document_id: str, run_id: str | None = Query(None),
                       session: Session = Depends(db)) -> dict:
    """All-notes index for a real document. Prefers the EXTRACTED note detail tables (the
    breakdowns parsed from the notes pages); falls back to the notes referenced by face
    line items when no detail tables were parsed.

    Reads the latest run, or one NAMED historical run when ``run_id`` is given — so the notes beside a
    historical statement are that run's notes."""
    run = _run_for_read(session, document_id, run_id)
    if run is None or not run.result:
        return {"notes": [], "count": 0, "linked": 0}

    details = _note_index(run.result.get("note_details", []))
    # `conf_pct` is NULL on both branches, deliberately and explicitly. A note carries no measured
    # confidence of its own — the categories below say which SOURCE the index was built from (a
    # parsed detail table, or the face lines citing the note), not how confident anything is — so
    # there is no percentage to serve, and the screen must say so instead of printing the literal
    # its category happens to map to. Absent-versus-null is the distinction the client needs to
    # tell "no measurement" from "not sent".
    # Sorted by ``_note_sort_key_str``, not by the key itself: the keys are strings now, so a plain
    # sort would read 1, 10, 16(b), 2 — the printed order is numeric with any sub-letter after it.
    if details:
        notes = [{"no": n, "title": details[n].get("title") or f"Note {n}",
                  "conf": "high", "conf_pct": None}
                 for n in sorted(details, key=_note_sort_key_str)]
        linked = sum(len(details[n].get("rows", [])) for n in details)
        return {"notes": notes, "count": len(notes), "linked": linked}

    grouped = _rows_by_note(_served_rows(run))
    notes = [{"no": n, "title": f"Note {n}", "conf": "med", "conf_pct": None}
             for n in sorted(grouped, key=_note_sort_key_str)]
    return {"notes": notes, "count": len(notes), "linked": sum(len(v) for v in grouped.values())}


@router.get("/{document_id}/notes/{note_no}", dependencies=[Depends(authorized_document)])
def get_document_note(document_id: str, note_no: str, locale: str = Depends(output_locale),
                      run_id: str | None = Query(None),
                      session: Session = Depends(db)) -> dict:
    """One note's detail for a real document: its EXTRACTED breakdown rows (label + period
    values) with the page they came from, plus the face line that cites it. Falls back to
    the face line items referencing the note when no detail table was parsed.

    ``periods`` is the same key, in the same order, that the statement routes serve, so ONE client
    field labels both screens. The Notes screen used to print "FY25"/"FY24" as literals above these
    very columns, which said something different from the Workspace on any filing whose periods are
    not those two.
    """
    run = _run_for_read(session, document_id, run_id)
    result = run.result if run and run.result else {}
    details = _note_index(result.get("note_details", []))
    faces = _rows_by_note(_served_rows(run))
    linked_face = faces.get(note_no, [])
    linked_label = linked_face[0].get("source_label") if linked_face else ""
    linked_key = linked_face[0].get("canonical_key") if linked_face else ""

    if note_no in details:
        d = details[note_no]
        detail_rows = []
        for row in d.get("rows", []):
            cur_v, prior_v = split_current_prior(row.get("values") or [])
            cur, prior = cur_v or {}, prior_v or {}
            detail_rows.append({
                "label": row.get("label", ""),
                "canonical_key": row.get("canonical_key"),
                "supports_face_key": row.get("supports_face_key"),
                "v1": _to_num(cur.get("value")) or 0,
                "v2": _to_num(prior.get("value")) or 0,
                # Role → emphasis (subtotal/total) and mapping confidence → a per-row badge,
                # so a real note detail shows the same role/confidence cues as the demo. The badge
                # carries the MEASURED percentage beside its category: the category alone left the
                # screen printing a per-category literal ("96%" on every 'high' row, whatever the row
                # scored), and the number it needs was being computed here and dropped.
                **({"kind": _note_row_kind(row)} if _note_row_kind(row) else {}),
                **(dict(zip(("conf", "conf_pct"), _conf_cat(row.get("confidence"))))
                   if isinstance(row.get("confidence"), (int, float)) else {}),
            })
        periods = _period_labels_from((r.get("values") or [] for r in d.get("rows", [])), locale)
        return {
            "no": note_no, "title": d.get("title") or f"Note {note_no}", "page": d.get("page", 0),
            # EVERY page the note was printed on, not only the first. A note continued across pages
            # is one note (see ``_note_index``), and a reader sent to its first page needs to know
            # the rest of it is overleaf rather than missing.
            "pages": d.get("pages") or ([d["page"]] if d.get("page") else []),
            # The folios for the same span, so the screen can CITE the note by the number printed
            # on its page while still scrolling the viewer by ``page``. Empty when the filing
            # printed none, which is the normal case for a spreadsheet.
            "printed_page": d.get("printed_page"),
            "printed_pages": d.get("printed_pages") or [],
            "linked_line": linked_key, "linked_label": linked_label,
            "rows": detail_rows,
            # Derived from exactly the value lists whose split_current_prior above produced v1/v2,
            # so a header cannot disagree with the column under it.
            "periods": periods,
            "table": _note_table_rows(d.get("rows", []), periods),
            # The same rows, one table per printed table, each with every column it prints.
            "tables": _note_tables(d.get("rows", []), periods),
            "reconciliation": _reconciliation_text(result.get("reconciliation", []), note_no),
        }

    # Fallback: the face items that reference the note.
    first = linked_face[0] if linked_face else None
    prov = (_cur_prior(first)[0] or {}).get("provenance") if first else None
    detail_rows = []
    for r in linked_face:
        cur, prior = _cur_prior(r)
        detail_rows.append({"label": r.get("source_label", ""),
                            "v1": _to_num((cur or {}).get("value")) or 0,
                            "v2": _to_num((prior or {}).get("value")) or 0})
    return {
        "no": note_no, "title": f"Note {note_no}",
        "page": (prov.get("page_index", 0) + 1) if prov else 0,
        "pages": [prov["page_index"] + 1] if prov else [],
        "printed_page": (prov.get("printed_page") if prov else None),
        "printed_pages": ([prov["printed_page"]] if prov and prov.get("printed_page") else []),
        "linked_line": linked_key, "linked_label": linked_label,
        "rows": detail_rows,
        # Same consolidated default `_cur_prior` uses for these fallback rows, so the header names
        # the columns the figures were read from.
        "periods": _period_labels_from((_basis_values(r, "consolidated") for r in linked_face),
                                       locale),
        "reconciliation": None,
    }


# --- the eight analyst buckets -----------------------------------------------------------------
# The segmentation itself is stored on the run (services/buckets.py) and holds MEMBERSHIP only: which
# face rows, which notes, which pages. These two endpoints join it to ``rows`` and ``note_details``,
# so a bucket's figures are served from the one place they are stored rather than from a copy.


def _bucket_store(run) -> dict | None:
    """The stored segmentation, or None for a run extracted before the segment stage existed.

    None is served as an explicit ``segmented: false`` rather than as eight empty buckets: a filing
    whose sections were never segmented and one whose sections are all empty are different answers,
    and only the first is fixed by re-running the extraction.
    """
    if not run or not run.result:
        return None
    return run.result.get("buckets") or None


@router.get("/{document_id}/buckets", dependencies=[Depends(authorized_document)])
def get_document_buckets(document_id: str, run_id: str | None = Query(None),
                         session: Session = Depends(db)) -> dict:
    """What each bucket holds, in the order a filing is read.

    Counts and page ranges only — call the detail route for a bucket's own rows and notes. Every
    face row is in exactly one bucket, so ``face_rows`` summed over the buckets equals the run's
    face row count; ``unresolved_face_rows`` says how many of them reached Others because nothing
    could place them, which is the number that measures coverage.

    NOTES DO NOT SUM THE SAME WAY. A note cited from two buckets is filed in both, so ``notes``
    summed over the buckets exceeds the filing's note count by the overlap. ``distinct_notes`` is
    the filing-level answer and each bucket's ``shared_notes`` names its duplicated members, so a
    caller needing a total can compute it rather than being handed a figure that double counts.
    """
    from app.services.buckets import BUCKETS

    run = _run_for_read(session, document_id, run_id)
    store = _bucket_store(run)
    if store is None:
        return {"segmented": False, "buckets": [], "unresolved_face_rows": 0,
                "unknown_sections": []}

    by_key = {seg.get("bucket"): seg for seg in store.get("segments", [])}
    buckets = []
    for key, label in BUCKETS:
        seg = by_key.get(key) or {}
        buckets.append({
            "bucket": key,
            "label": label,
            "face_rows": len(seg.get("face_item_ids") or []),
            "notes": len(seg.get("note_numbers") or []),
            "note_numbers": list(seg.get("note_numbers") or []),
            "shared_notes": list(seg.get("shared_notes") or []),
            # 1-based, as every page number this API serves is.
            "face_pages": [p + 1 for p in (seg.get("face_pages") or [])],
            "note_pages": [p + 1 for p in (seg.get("note_pages") or [])],
            "sections": list(seg.get("sections") or []),
        })
    return {
        "segmented": True,
        "buckets": buckets,
        # Distinct across the whole filing, because the per-bucket counts above deliberately
        # double-count a shared note and adding them up is therefore the wrong total.
        "distinct_notes": len({n for b in buckets for n in b["note_numbers"]}),
        "unresolved_face_rows": len(store.get("unresolved_face_item_ids") or []),
        "unresolved_notes": list(store.get("unresolved_note_numbers") or []),
        # A section of the filing this taxonomy has no bucket for. Its rows are in Others; naming
        # it here is what stops a swallowed section reading like a covered one.
        "unknown_sections": list(store.get("unknown_sections") or []),
    }


@router.get("/{document_id}/buckets/{bucket}", dependencies=[Depends(authorized_document)])
def get_document_bucket(document_id: str, bucket: str,
                        run_id: str | None = Query(None),
                        session: Session = Depends(db)) -> dict:
    """One bucket's own source: its face rows and the notes filed under it.

    A note cited from two buckets is filed in both and its content is served in both, because an
    analyst reading current liabilities needs the borrowings note in front of them and so does one
    reading non-current liabilities. ``shared_notes`` names which of the notes below are also filed
    elsewhere — the figures of those notes appear more than once across the buckets, so a caller
    adding the buckets up has to subtract the overlap.
    """
    from app.services.buckets import BUCKET_LABELS

    if bucket not in BUCKET_LABELS:
        raise HTTPException(status_code=404, detail=f"Unknown bucket: {bucket}")
    run = _run_for_read(session, document_id, run_id)
    store = _bucket_store(run)
    if store is None:
        return {"segmented": False, "bucket": bucket, "label": BUCKET_LABELS[bucket],
                "rows": [], "notes": [], "shared_notes": []}

    seg = next((x for x in store.get("segments", []) if x.get("bucket") == bucket), {})
    wanted = set(seg.get("face_item_ids") or [])
    unresolved = set(store.get("unresolved_face_item_ids") or [])
    numbers = {str(n) for n in (seg.get("note_numbers") or [])}
    notes = [n for n in (run.result.get("note_details") or []) if str(n.get("no")) in numbers]
    by_number = {str(n.get("no")): n for n in notes}
    # Joined by id and served in the run's own row order, which is the order the rows were printed.
    #
    # EACH FACE ROW CARRIES THE NOTES THAT DETAIL IT, in full, right here — not a note number the
    # reader has to go and look up. ``notes`` on the row is the linkage the extraction recorded
    # (only notes it actually parsed, see ``extractions._linked_notes``), and this resolves it
    # against this section's own note bodies. Restricted to the notes filed in THIS section, so a
    # borrowings note split across current and non-current appears under the row that cites it in
    # the section being read, and a section's payload never smuggles in another's content.
    #
    # ``is_note`` is on every note object for the same reason ``printed_in`` is on every row: a note
    # line and a face line have the same shape and a note's lines sum to a figure the face already
    # reports, so anything adding both up double-counts the filing. The bifurcation has to be
    # readable from the payload, not inferred from which key it arrived under.
    rows = []
    for r in _served_rows(run):
        if r.get("id") not in wanted:
            continue
        cited = [by_number[n] for n in (r.get("notes") or []) if n in by_number]
        rows.append({**r, "unresolved": r.get("id") in unresolved,
                     "note_details": [{**n, "is_note": True} for n in cited] or None})
    return {
        "segmented": True,
        "bucket": bucket,
        "label": BUCKET_LABELS[bucket],
        "sections": list(seg.get("sections") or []),
        "face_pages": [p + 1 for p in (seg.get("face_pages") or [])],
        "note_pages": [p + 1 for p in (seg.get("note_pages") or [])],
        "rows": rows,
        # The section's notes as a set as well as per row: a note this section holds that NO row in
        # it cites (placed from its own content — see ``buckets._bucket_from_note_content``) belongs
        # to the section and would otherwise be invisible here.
        "notes": [{**n, "is_note": True} for n in notes],
        "shared_notes": list(seg.get("shared_notes") or []),
    }


@router.get("/{document_id}", dependencies=[Depends(authorized_document)])
def get_document(document_id: str, session: Session = Depends(db)) -> dict:
    from app.db.models import Document

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return {
        "id": row.id,
        "filename": row.filename,
        "status": row.status,
        "format": row.fmt,
        "locale": row.locale,
        "page_count": row.page_count,
        "integrity_report": row.integrity_report,
    }


@router.get("/{document_id}/pages/{page_index}/image", dependencies=[Depends(authorized_document)])
def get_page_image(
    document_id: str,
    page_index: int,
    dpi: int = Query(110, ge=50, le=300),
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
) -> Response:
    """Rasterize one PDF page to PNG — the backdrop the frontend draws the value's
    normalized bbox over (click-to-source). PDF only; spreadsheets have no page image."""
    from app.db.models import Document

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if row.fmt != "pdf":
        raise HTTPException(status_code=400, detail="Page images are only available for PDFs")
    try:
        import fitz
    except ImportError:  # pragma: no cover - PyMuPDF is a core dep
        raise HTTPException(status_code=501, detail="PDF rendering unavailable")
    data = store.get(row.object_key)
    try:
        pdf = fitz.open(stream=data, filetype="pdf")
        if page_index < 0 or page_index >= pdf.page_count:
            raise HTTPException(status_code=404, detail="Page out of range")
        png = pdf[page_index].get_pixmap(dpi=dpi).tobytes("png")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not render page: {exc}")
    return Response(content=png, media_type="image/png",
                    headers={"Cache-Control": "private, max-age=300"})


@router.get("/{document_id}/search", dependencies=[Depends(authorized_document)])
def search_document_text(
    document_id: str,
    q: str = Query(..., min_length=2, max_length=120),
    limit: int = Query(80, ge=1, le=300),
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
) -> dict:
    """Find ``q`` in the document's text layer, as page + normalized box per hit.

    The viewer renders pages as images, so it has no text of its own to search — and an analyst
    checking a figure needs to get to a page by what it SAYS, not only by the position an extracted
    value happens to carry. The boxes come back in the same normalized page space as provenance, so
    a hit is highlighted by exactly the overlay a picked value is.

    A scanned page has no text layer and cannot be searched; the count of those is returned rather
    than left to look like an absence of matches. (Their OCR text is not retained per word, so there
    is nothing to give a box to.)
    """
    from app.db.models import Document

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if row.fmt != "pdf":
        raise HTTPException(status_code=400, detail="Text search is only available for PDFs")
    try:
        import fitz
    except ImportError:  # pragma: no cover - PyMuPDF is a core dep
        raise HTTPException(status_code=501, detail="PDF rendering unavailable")

    folios = {(p.get("index", 0) or 0): p.get("printed_page")
              for p in _document_pages(row, store)}
    scanned = sum(1 for p in _document_pages(row, store) if p.get("source_kind") == "scanned")
    needle = q.strip()
    hits: list[dict] = []
    truncated = False
    try:
        pdf = fitz.open(stream=store.get(row.object_key), filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not open document: {exc}")
    for index in range(pdf.page_count):
        if len(hits) >= limit:
            truncated = True
            break
        page = pdf[index]
        try:
            found = page.search_for(needle)
        except Exception:  # noqa: BLE001 — one unreadable page must not fail the search
            continue
        if not found:
            continue
        w, h = max(page.rect.width, 1.0), max(page.rect.height, 1.0)
        lines = _text_lines_for_snippets(page)
        for rect in found:
            if len(hits) >= limit:
                truncated = True
                break
            hits.append({
                "page_index": index,
                "printed_page": folios.get(index),
                "bbox": {"x0": max(0.0, rect.x0 / w), "y0": max(0.0, rect.y0 / h),
                         "x1": min(1.0, rect.x1 / w), "y1": min(1.0, rect.y1 / h)},
                "snippet": _snippet_at(lines, rect) or needle,
            })
    pdf.close()
    return {"query": needle, "hits": hits, "count": len(hits),
            "truncated": truncated, "scanned_pages": scanned}


def _text_lines_for_snippets(page) -> list[tuple[tuple[float, float, float, float], str]]:
    """(box, text) for each text line of the page — the context a hit is quoted from."""
    try:
        blocks = page.get_text("dict").get("blocks", [])
    except Exception:  # noqa: BLE001
        return []
    out = []
    for block in blocks:
        for line in block.get("lines", []):
            text = "".join(sp.get("text", "") for sp in line.get("spans", [])).strip()
            if text:
                out.append((tuple(line.get("bbox") or (0.0, 0.0, 0.0, 0.0)), text))
    return out


def _snippet_at(lines: list[tuple[tuple[float, float, float, float], str]], rect,
                width: int = 120) -> str | None:
    """The printed line a hit falls on, trimmed — so a result reads as the sentence it came from."""
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    best: tuple[float, str] | None = None
    for (x0, y0, x1, y1), text in lines:
        if x0 - 1 <= cx <= x1 + 1 and y0 - 1 <= cy <= y1 + 1:
            area = max(x1 - x0, 0.0) * max(y1 - y0, 0.0)
            if best is None or area < best[0]:
                best = (area, text)
    if best is None:
        return None
    return best[1][:width] + ("…" if len(best[1]) > width else "")


@router.get("/{document_id}/cell-context", dependencies=[Depends(authorized_document)])
def get_cell_context(
    document_id: str,
    sheet: str = Query(..., description="Sheet name the value came from"),
    cell: str = Query(..., description="Cell reference, e.g. C14"),
    radius: int = Query(4, ge=1, le=12),
    session: Session = Depends(db),
    store: LocalObjectStore = Depends(object_store),
) -> dict:
    """A window of cells around a value's origin — the spreadsheet click-to-source
    backdrop (mirrors the PDF page image for XLSX sources)."""
    from app.db.models import Document
    from app.services.excel_extract import cell_context

    row = session.get(Document, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if row.fmt != "xlsx":
        raise HTTPException(status_code=400, detail="Cell context is only available for spreadsheets")
    data = store.get(row.object_key)
    try:
        return cell_context(data, sheet=sheet, cell=cell, radius=radius)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Sheet not found: {sheet}")
