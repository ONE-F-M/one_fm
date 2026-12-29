import frappe
from frappe.query_builder import DocType
from ...api import get_categories, remove_html_tags
def get_context(context):
    context.title = frappe.form_dict.subcategory.replace('-', ' ')
    context.categories = get_categories()
    Article = DocType("Help Article")
    context.articles = (
        frappe.qb.from_(Article)
        .select(Article.name, Article.title, Article.route, Article.content)
        .where(Article.published == 1)
        .where(Article.subcategory == frappe.form_dict.subcategory.replace('-', ' '))
    ).run(as_dict=True)
    for i in context.articles:
        if i.content:
            i.content = remove_html_tags(i.content)[:50]
        else:
            i.content = ''
    return context
