import frappe
from frappe.query_builder import DocType
from frappe.query_builder.functions import Count
from ..api import get_categories, remove_html_tags
def get_context(context):
    context.categories = get_categories()
    context.search_data = search_article(text=frappe.form_dict.q, page=frappe.form_dict.page)
    return context


def search_article(text=None, page=None):
    if not text:
        return {}
    # check if search request
    pagination = paginate(text, page) #pass to pagination

    return pagination



def paginate(text, page=0, paginate_by=5):
    prev, next, search = 0, 0, False
    Article = DocType("Help Article")
    pattern = f"%{text}%"
    matches = (Article.published == 1) & (Article.title.like(pattern) | Article.content.like(pattern))
    query = (
        frappe.qb.from_(Article)
        .select(
            Article.name, Article.title, Article.content, Article.creation,
            Article.category, Article.subcategory, Article.route,
        )
        .where(matches)
        .groupby(Article.title)
        .limit(paginate_by)
    )

    if(page):
        page = int(page)
        results = query.offset((page*paginate_by)-paginate_by).run(as_dict=True)
        next_set = query.offset(page*paginate_by).run(as_dict=True)
        if(next_set):
            prev, next = page-1, page+1
        else:
            prev, next = page-1, 0
    else:
        count = frappe.qb.from_(Article).select(Count(Article.name)).where(matches).run()[0][0]
        if(count>paginate_by):
            prev, next = 0, 2
        results = query.run(as_dict=True)


    if(text):
        search=True
    # strip html
    for i in results:
        i.creation = i.creation.date()
        i.content = remove_html_tags(i.content)[:200]+'...'
        if text in i.content:
            i.content = i.content.replace(text, f'<i class="text-warning">{text}</i>')
        if text in i.title:
            i.title = i.title.replace(text, f'<i class="text-warning">{text}</i>')

    return frappe._dict({
        'results': results,
        'prev': prev,
        'next': next,
        'search':search,
        'q':text
    })
