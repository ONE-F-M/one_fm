import frappe, re
from frappe.query_builder import DocType


def get_categories():
    """
        Get all categories and sub categories
    """
    if frappe.session.user=='Guest':
        raise  frappe.exceptions.PermissionError('Please login to continue')
    Category = DocType("Help Category")
    query = (
        frappe.qb.from_(Category)
        .select(
            Category.name, Category.category_name, Category.is_subcategory,
            Category.category, Category.route, Category.category_description,
        )
        .where(Category.published == 1)
    ).run(as_dict=True)

    # sort and group
    categories = {}
    subcats_remove = []
    for i in query:
        if(i.category_description):
            i.category_description = remove_html_tags(i.category_description)[:50]+'...'
        else:
            i.category_description = ''
        if(not i.is_subcategory):
            if(not categories.get(i.name)):
                categories[i.name] = {'info': i, 'subcat':[]}
        else:
            subcats_remove.append(i)

    for i in subcats_remove:
        categories[i.category]['subcat'].append(i)

    return categories

def remove_html_tags(text):
    """Remove html tags from a string"""
    clean = re.compile('<.*?>')
    filtered = re.sub(clean, ' ', text)
    return re.sub(' +', ' ', filtered)
