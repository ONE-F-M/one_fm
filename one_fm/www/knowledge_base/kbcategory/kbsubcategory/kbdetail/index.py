import frappe, random
from frappe.query_builder import DocType
from ....api import get_categories, remove_html_tags
def get_context(context):
    context.categories = get_categories()
    doc = frappe.get_doc("Help Article", frappe.form_dict.article)
    if not doc.published:
        raise frappe.DoesNotExistError
    context.doc = doc
    try:
        Article = DocType("Help Article")
        related_article = (
            frappe.qb.from_(Article)
            .select(
                Article.name, Article.title, Article.route,
                Article.category, Article.subcategory, Article.content,
            )
            .where(Article.published == 1)
            .where(Article.subcategory == doc.subcategory)
            .where(Article.name != doc.name)
        ).run(as_dict=True)
        if len(related_article)>3:
            related_article = random.sample(related_article, 3)
        for i in related_article:
            i.content = remove_html_tags(i.content)[:100]+'...'
            context.related_article = related_article
    except Exception as e:
        context.related_article = []
    print(context.related_article)
    return context
