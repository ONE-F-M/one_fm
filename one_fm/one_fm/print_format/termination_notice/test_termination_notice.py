# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The bilingual Termination Notice printed from a Termination, rendered from an unsaved record."""

import json
import re

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.tests.utils import make_employee

FORMAT_JSON = ("one_fm", "one_fm", "print_format", "termination_notice", "termination_notice.json")


def _definition():
	return json.loads(frappe.read_file(frappe.get_app_path(*FORMAT_JSON)))


def _text(html):
	"""The letter as a reader sees it."""
	html = re.sub(r"<style.*?</style>", "", html, flags=re.S)
	html = (
		html.replace("&ldquo;", "\u201c")
		.replace("&rdquo;", "\u201d")
		.replace("&laquo;", "\u00ab")
		.replace("&raquo;", "\u00bb")
	)
	return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace("&amp;", "&").strip()


class TestTerminationNotice(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		employee = make_employee("termination_notice_test@example.com")
		cls.employee = (
			employee.name
			if employee
			else frappe.db.get_value("Employee", {"user_id": "termination_notice_test@example.com"})
		)

	def render(self, **fields):
		doc = frappe.new_doc("Termination")
		doc.update(
			{
				"employee": self.employee,
				"employee_name": "Test Employee",
				"creation": "2026-12-20 10:15:00",
				**fields,
			}
		)
		return frappe.render_template(_definition()["html"], {"doc": doc})

	def test_article_41_b_clause_5_prints_article_clause_and_wording_in_both_languages(self):
		text = _text(
			self.render(
				article_type="Article 41 b",
				article_clause_b="5 - Repeatedly violated the employer's instructions",
				article_type_arabic="المادة ٤١ (ب)",
				article_clause_b_arabic="5 - إذا ثبتت مخالفته المتكررة لتعليمات صاحب العمل",
			)
		)
		self.assertIn("Private Sector - Article 41 (b) - Clause (5) which stated that:", text)
		self.assertIn("\u201cRepeatedly violated the employer's instructions\u201d", text)
		self.assertIn("حيث تنص المادة ٤١ (ب) - (5) على أن:", text)
		self.assertIn("\u00abإذا ثبتت مخالفته المتكررة لتعليمات صاحب العمل\u00bb", text)

	def test_article_44_prints_its_wording_without_a_clause_number(self):
		text = _text(
			self.render(
				article_type="Article 44",
				article_clause="Lack of need for this job",
				article_type_arabic="المادة ٤٤",
				article_44_clause_arabic="لعدم الحاجة للوظيفة",
			)
		)
		self.assertIn("Private Sector - Article 44 which stated that:", text)
		self.assertNotIn("Clause (", text)
		self.assertIn("\u201cLack of need for this job\u201d", text)
		self.assertIn("حيث تنص المادة ٤٤ على أن:", text)
		self.assertIn("\u00abلعدم الحاجة للوظيفة\u00bb", text)

	def test_empty_arabic_fields_follow_the_english_selection(self):
		cases = (
			(
				"Article 41 a",
				"article_44_clause",
				"2 - Obtained employment through cheating or fraud",
				"٤١ (أ) - (2)",
				"إذا ثبت أن العامل قد حصل على العمل نتيجة غش أو تدليس",
			),
			(
				"Article 41 b",
				"article_clause_b",
				"4 - Breached or failed to abide by contract or Law obligations",
				"٤١ (ب) - (4)",
				"إذا أخل أو قصر في أي من الإلتزامات المفروضة عليه بنصوص العقد وأحكام هذا القانون",
			),
			("Article 44", "article_clause", "Lack of need for this job", "٤٤ على أن", "لعدم الحاجة للوظيفة"),
		)
		for article, field, value, article_ar, clause_ar in cases:
			with self.subTest(article=article):
				text = _text(self.render(article_type=article, **{field: value}))
				self.assertIn(article_ar, text)
				self.assertIn(clause_ar, text)

	def test_arabic_article_without_arabic_clause_takes_the_english_clause_number(self):
		text = _text(
			self.render(
				article_type="Article 41 b",
				article_clause_b="3 - Assaulted a colleague, the employer or deputy",
				article_type_arabic="المادة ٤١ (ب)",
			)
		)
		self.assertIn("٤١ (ب) - (3)", text)
		self.assertIn(
			"إذا وقع منه اعتداء على أحد زملائه أو على صاحب العمل أو من ينوب عنه أثناء العمل أو بسببه", text
		)

	def test_name_civil_id_date_subject_closing_and_signatory(self):
		frappe.db.set_value("Employee", self.employee, "one_fm_civil_id", "290010112345")
		text = _text(self.render(article_type="Article 44", article_clause="Lack of need for this job"))
		self.assertIn(f"Date: {frappe.utils.formatdate('2026-12-20')}", text)
		self.assertIn("Test Employee Civil ID No: 290010112345", text)
		self.assertIn("Subject: Termination Notice", text)
		self.assertIn("الموضوع: إخطار بإنهاء الخدمة", text)
		self.assertIn("We at One Facilities Management W.L.L wish you success", text)
		self.assertIn("نتمنى لك شركة ون لإدارة المرافق ذ.م.م التوفيق", text)
		self.assertIn("Saud Bader Ibrahim Almsaibeeh Director of Finance & HR", text)
		self.assertIn("سعود بدر ابراهيم المصيبيح مدير المالية والموارد البشرية", text)

	def test_civil_id_line_is_blank_without_a_civil_id_or_an_employee(self):
		frappe.db.set_value("Employee", self.employee, "one_fm_civil_id", "")
		self.assertIn("Civil ID No: Subject", _text(self.render(article_type="Article 44")))
		self.assertIn("Civil ID No: Subject", _text(self.render(employee=None, article_type="Article 44")))

	def test_employee_name_prints_as_text(self):
		self.assertIn(
			"&lt;b&gt;X&lt;/b&gt;", self.render(employee_name="<b>X</b>", article_type="Article 44")
		)

	def test_logo_is_at_the_top_and_arabic_cells_are_right_to_left(self):
		html = self.render(article_type="Article 44", article_clause="Lack of need for this job")
		self.assertLess(html.index('src="/files/onefmlogo.png"'), html.index("Subject: Termination Notice"))
		self.assertEqual(html.count('class="ar" dir="rtl"'), 5)

	def test_every_rule_is_scoped_under_print_format(self):
		css = re.sub(r"/\*.*?\*/", "", _definition()["css"], flags=re.S)
		for selector in re.findall(r"([^{}]+)\{", css):
			self.assertTrue(selector.strip().startswith(".print-format"), selector)

	def test_english_and_arabic_clause_options_pair_up(self):
		meta = frappe.get_meta("Termination")
		for english, arabic in (
			("article_44_clause", "article_clause_arabic"),
			("article_clause_b", "article_clause_b_arabic"),
			("article_clause", "article_44_clause_arabic"),
		):
			english_options = [o for o in meta.get_field(english).options.split("\n") if o]
			arabic_options = [o for o in meta.get_field(arabic).options.split("\n") if o]
			self.assertEqual(len(english_options), len(arabic_options), english)
