import frappe
from frappe.query_builder import DocType
from ..api import get_categories, remove_html_tags
def get_context(context):
    context.title = frappe.form_dict.category.replace('-', ' ')
    context.categories = get_categories()
    Category = DocType("Help Category")
    context.subcategory = (
        frappe.qb.from_(Category)
        .select(Category.name, Category.category_name, Category.route, Category.category_description)
        .where(Category.published == 1)
        .where(Category.category == frappe.form_dict.category.replace('-', ' '))
    ).run(as_dict=True)
    for i in context.subcategory:
        if i.category_description:
            i.category_description = remove_html_tags(i.category_description)[:50]
        else:
            i.category_description = ''
    return context
